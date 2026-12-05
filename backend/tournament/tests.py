import io
import tempfile

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from .models import Match, Season, Team, Tournament, KnockoutStage, KnockoutTie, KnockoutMatch
from .services import compute_standings, create_season, end_season, generate_fixtures, plan_knockout, round_robin_pairs, setup_knockout


class FixtureTests(TestCase):
    def test_single_round_even(self):
        rounds = round_robin_pairs([1, 2, 3, 4])
        self.assertEqual(len(rounds), 3)
        pairs = {frozenset(p) for r in rounds for p in r}
        self.assertEqual(len(pairs), 6)

    def test_odd_teams_get_byes(self):
        rounds = round_robin_pairs([1, 2, 3, 4, 5])
        self.assertEqual(sum(len(r) for r in rounds), 10)
        for r in rounds:
            ids = [x for p in r for x in p]
            self.assertEqual(len(ids), len(set(ids)))

    def test_double_round(self):
        rounds = round_robin_pairs([1, 2, 3, 4], double_round=True)
        flat = [p for r in rounds for p in r]
        self.assertEqual(len(flat), 12)
        self.assertEqual(len(set(flat)), 12)  # every (home, away) ordered pair unique


class StandingsTests(TestCase):
    def setUp(self):
        self.t = Tournament.objects.create(name="Cup")
        self.season = Season.objects.create(tournament=self.t, number=1)
        self.a = Team.objects.create(tournament=self.t, player_name="A", club_name="A")
        self.b = Team.objects.create(tournament=self.t, player_name="B", club_name="B")
        self.c = Team.objects.create(tournament=self.t, player_name="C", club_name="C")
        self.season.teams.add(self.a, self.b, self.c)

    def test_table_and_ordering(self):
        Match.objects.create(season=self.season, round=1, home=self.a, away=self.b, home_goals=3, away_goals=0)
        Match.objects.create(season=self.season, round=2, home=self.b, away=self.c, home_goals=1, away_goals=1)
        Match.objects.create(season=self.season, round=3, home=self.c, away=self.a)  # unplayed
        rows = compute_standings(self.season)
        self.assertEqual([r["player_name"] for r in rows], ["A", "C", "B"])
        self.assertEqual(rows[0]["points"], 3)
        self.assertEqual(rows[0]["gd"], 3)
        self.assertEqual(rows[2]["points"], 1)
        self.assertEqual(rows[2]["gd"], -3)

    def test_generate_refuses_twice(self):
        generate_fixtures(self.season)
        with self.assertRaises(ValueError):
            generate_fixtures(self.season)


def png(name="a.png"):
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "green").save(buf, "PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ApiTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser("admin", password="pw-Admin-123")
        self.staff_user = User.objects.create_user("staff_user", password="pw-Staff-123", is_staff=True)
        self.org = User.objects.create_user("org", password="pw-Org-12345")
        self.org.groups.add(Group.objects.get_or_create(name="Organizer")[0])
        self.nobody = User.objects.create_user("nobody", password="pw-None-1234")
        self.t = Tournament.objects.create(name="Cup")
        self.season = Season.objects.create(tournament=self.t, number=1)
        for n in "ABCD":
            team = Team.objects.create(tournament=self.t, player_name=n, club_name=n)
            self.season.teams.add(team)
        self.c = APIClient()

    def as_(self, user):
        self.c.force_authenticate(user)
        return self.c

    # --- public reads ---
    def test_public_reads(self):
        generate_fixtures(self.season)
        self.assertEqual(self.c.get("/api/tournaments/").status_code, 200)
        self.assertEqual(len(self.c.get(f"/api/seasons/{self.season.id}/standings/").json()), 4)
        self.assertEqual(len(self.c.get(f"/api/seasons/{self.season.id}/fixtures/?round=1").json()), 2)

    def test_team_details_fields(self):
        generate_fixtures(self.season)
        m = self.season.matches.first()
        m.home_goals, m.away_goals = 2, 1
        m.save()
        d = self.c.get(f"/api/teams/{m.home_id}/").json()
        self.assertEqual(d["stats"]["played"], 1)
        self.assertEqual(d["matches_total"], 3)
        self.assertEqual(d["career_played"], 1)
        self.assertEqual(d["form"], ["W"])
        self.assertIn("lineup_image", d)

    def test_career_played_spans_tournaments(self):
        t2 = Tournament.objects.create(name="Cup 2")
        s2 = Season.objects.create(tournament=t2, number=1)
        a2 = Team.objects.create(tournament=t2, player_name="a", club_name="X")
        b2 = Team.objects.create(tournament=t2, player_name="Z", club_name="Z")
        s2.teams.add(a2, b2)
        Match.objects.create(season=s2, round=1, home=a2, away=b2, home_goals=1, away_goals=0)

        a1 = self.t.teams.get(player_name="A")
        Match.objects.create(
            season=self.season, round=1, home=a1, away=self.t.teams.get(player_name="B"),
            home_goals=0, away_goals=0
        )
        self.assertEqual(self.c.get(f"/api/teams/{a1.id}/").json()["career_played"], 2)

    # --- auth ---
    def test_login(self):
        ok = self.c.post("/api/auth/login/", {"username": "org", "password": "pw-Org-12345"}, format="json")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["role"], "organizer")
        admin = self.c.post("/api/auth/login/", {"username": "admin", "password": "pw-Admin-123"}, format="json")
        self.assertEqual(admin.json()["role"], "admin")
        bad = self.c.post("/api/auth/login/", {"username": "org", "password": "nope"}, format="json")
        self.assertEqual(bad.status_code, 400)
        norole = self.c.post("/api/auth/login/", {"username": "nobody", "password": "pw-None-1234"}, format="json")
        self.assertEqual(norole.status_code, 403)

    def test_token_works_and_logout_revokes(self):
        tok = self.c.post("/api/auth/login/", {"username": "org", "password": "pw-Org-12345"},
                          format="json").json()["token"]
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f"Token {tok}")
        self.assertEqual(c.get("/api/auth/me/").json()["role"], "organizer")
        self.assertEqual(c.post("/api/auth/logout/").status_code, 204)
        self.assertEqual(c.get("/api/auth/me/").status_code, 401)

    # --- permissions ---
    def test_anonymous_and_norole_cannot_write(self):
        self.assertEqual(self.c.post("/api/tournaments/", {"name": "X"}, format="json").status_code, 401)
        self.as_(self.nobody)
        self.assertEqual(self.c.post("/api/tournaments/", {"name": "X"}, format="json").status_code, 403)
        url = f"/api/seasons/{self.season.id}/generate-fixtures/"
        self.assertEqual(self.c.post(url).status_code, 403)

    def test_organizer_creates_tournament_and_team_with_images(self):
        self.as_(self.org)
        r = self.c.post("/api/tournaments/", {"name": "New Cup"}, format="json")
        self.assertEqual(r.status_code, 201)
        tid = r.json()["id"]
        r = self.c.post(f"/api/tournaments/{tid}/teams/",
                        {"club_name": "Barca", "player_name": "Ahmed", "efootball_id": "123",
                         "lineup_image": png("l.png"), "logo": png("g.png")}, format="multipart")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertTrue(r.json()["lineup_image"].startswith("/media/lineups/"))
        dup = self.c.post(f"/api/tournaments/{tid}/teams/",
                          {"club_name": "Other", "player_name": "ahmed"}, format="multipart")
        self.assertEqual(dup.status_code, 400)

    def test_rejects_non_image_upload(self):
        self.as_(self.org)
        bad = SimpleUploadedFile("x.png", b"not an image", content_type="image/png")
        r = self.c.post(f"/api/tournaments/{self.t.id}/teams/",
                        {"club_name": "C", "player_name": "New", "lineup_image": bad}, format="multipart")
        self.assertEqual(r.status_code, 400)

    def test_team_added_mid_season_is_inactive_and_locked(self):
        self.as_(self.org)
        generate_fixtures(self.season)                     # season is now ongoing
        r = self.c.post(f"/api/tournaments/{self.t.id}/teams/",
                        {"club_name": "C", "player_name": "Late"}, format="multipart")
        self.assertEqual(r.status_code, 201)
        self.assertFalse(r.json()["is_active"])
        r = self.c.patch(f"/api/teams/{r.json()['id']}/", {"is_active": True}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_only_admin_deletes_tournament(self):
        self.as_(self.org)
        self.assertEqual(self.c.delete(f"/api/tournaments/{self.t.id}/").status_code, 403)
        self.as_(self.admin)
        self.assertEqual(self.c.delete(f"/api/tournaments/{self.t.id}/").status_code, 204)

    def test_score_entry(self):
        generate_fixtures(self.season)
        m = self.season.matches.first()
        self.assertEqual(self.c.patch(f"/api/matches/{m.id}/", {"home_goals": 1, "away_goals": 0}, format="json").status_code, 401)
        self.as_(self.org)
        r = self.c.patch(f"/api/matches/{m.id}/", {"home_goals": 3, "away_goals": 2}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "played")
        half = self.c.patch(f"/api/matches/{m.id}/", {"home_goals": None}, format="json")
        self.assertEqual(half.status_code, 400)
        clear = self.c.patch(f"/api/matches/{m.id}/", {"home_goals": None, "away_goals": None}, format="json")
        self.assertEqual(clear.json()["status"], "scheduled")
        neg = self.c.patch(f"/api/matches/{m.id}/", {"home_goals": -1, "away_goals": 0}, format="json")
        self.assertEqual(neg.status_code, 400)


class KnockoutManualAllocationTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser("admin_ko", password="pw-Admin-123")
        self.staff = User.objects.create_user("staff_ko", password="pw-Staff-123", is_staff=True)
        self.org = User.objects.create_user("org_ko", password="pw-Org-12345")
        self.org.groups.add(Group.objects.get_or_create(name="Organizer")[0])
        self.nobody = User.objects.create_user("nobody_ko", password="pw-None-1234")

        self.t = Tournament.objects.create(name="Cup KO")
        self.season = Season.objects.create(tournament=self.t, number=1)
        self.teams = [
            Team.objects.create(tournament=self.t, player_name=f"Player_{n}", club_name=f"Club_{n}")
            for n in range(1, 5)
        ]
        self.season.teams.add(*self.teams)
        generate_fixtures(self.season)

        # Complete all league matches so season can be finished and knockout created
        for m in self.season.matches.all():
            m.home_goals, m.away_goals = 1, 0
            m.save()
        self.season.status = "finished"
        self.season.save()

        # Setup 4-team knockout with single leg
        self.stage = setup_knockout(
            self.season,
            qualifying_teams=4,
            round_legs={"semi_final": 1, "final": 1},
            third_place_match=False,
            seeding="manual",
        )
        self.c = APIClient()

    def test_manual_allocation_and_score_saving_by_staff_and_organizer(self):
        # 1. Staff user rearranges the bracket manually: [team 3, team 0, team 2, team 1]
        t_ids = [t.id for t in self.teams]
        manual_slots = [t_ids[3], t_ids[0], t_ids[2], t_ids[1]]

        self.c.force_authenticate(self.staff)
        arrange_res = self.c.post(
            f"/api/seasons/{self.season.id}/knockout/arrange/",
            {"slots": manual_slots},
            format="json",
        )
        self.assertEqual(arrange_res.status_code, 200, arrange_res.content)

        # Verify round 1 ties have been created with our manual arrangement
        round_1_ties = KnockoutTie.objects.filter(stage=self.stage, round_type="semi_final").order_by("tie_number")
        self.assertEqual(len(round_1_ties), 2)
        self.assertEqual(round_1_ties[0].home_id, t_ids[3])
        self.assertEqual(round_1_ties[0].away_id, t_ids[0])
        self.assertEqual(round_1_ties[1].home_id, t_ids[2])
        self.assertEqual(round_1_ties[1].away_id, t_ids[1])

        # 2. Get the match of the first tie
        match = round_1_ties[0].matches.first()
        self.assertIsNotNone(match)

        # 3. Enter score using PATCH by staff user
        patch_res = self.c.patch(
            f"/api/knockout/matches/{match.id}/score/",
            {"home_goals": 2, "away_goals": 1},
            format="json",
        )
        self.assertEqual(patch_res.status_code, 200, patch_res.content)
        match.refresh_from_db()
        self.assertEqual(match.status, "played")
        self.assertEqual(match.home_goals, 2)
        self.assertEqual(match.away_goals, 1)

        # Winner should advance
        round_1_ties[0].refresh_from_db()
        self.assertEqual(round_1_ties[0].winner_id, t_ids[3])

        # 4. Enter score for the second semi-final using POST by organizer
        match2 = round_1_ties[1].matches.first()
        self.c.force_authenticate(self.org)
        post_res = self.c.post(
            f"/api/knockout/matches/{match2.id}/score/",
            {"home_goals": 0, "away_goals": 3},
            format="json",
        )
        self.assertEqual(post_res.status_code, 200, post_res.content)
        match2.refresh_from_db()
        self.assertEqual(match2.status, "played")

        # Winner of tie 2 should be away team (team 1)
        round_1_ties[1].refresh_from_db()
        self.assertEqual(round_1_ties[1].winner_id, t_ids[1])

        # The final tie should now have both teams (team 3 vs team 1)
        final_tie = KnockoutTie.objects.get(stage=self.stage, round_type="final")
        self.assertEqual(final_tie.home_id, t_ids[3])
        self.assertEqual(final_tie.away_id, t_ids[1])
        final_match = final_tie.matches.first()
        self.assertIsNotNone(final_match)

        # 5. Score final match
        final_res = self.c.patch(
            f"/api/knockout/matches/{final_match.id}/score/",
            {"home_goals": 1, "away_goals": 0},
            format="json",
        )
        self.assertEqual(final_res.status_code, 200)

        # Check stage status is finished and champion is crowned
        self.stage.refresh_from_db()
        self.assertEqual(self.stage.status, "finished")
        self.assertEqual(self.stage.champion_id, t_ids[3])

    def test_unauthenticated_cannot_save_knockout_score(self):
        match = KnockoutMatch.objects.filter(tie__stage=self.stage).first()
        # Anonymous
        self.assertEqual(
            self.c.patch(f"/api/knockout/matches/{match.id}/score/", {"home_goals": 1, "away_goals": 0}, format="json").status_code,
            401,
        )
        # Non-staff regular user
        self.c.force_authenticate(self.nobody)
        self.assertEqual(
            self.c.patch(f"/api/knockout/matches/{match.id}/score/", {"home_goals": 1, "away_goals": 0}, format="json").status_code,
            403,
        )


class DisqualificationTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.org = User.objects.create_user("org_dq", password="pw-Org-12345")
        self.org.groups.add(Group.objects.get_or_create(name="Organizer")[0])

        self.t = Tournament.objects.create(name="DQ Cup")
        self.season = Season.objects.create(tournament=self.t, number=1)
        self.teams = [
            Team.objects.create(tournament=self.t, player_name=f"P{n}", club_name=f"C{n}")
            for n in range(1, 5)
        ]
        self.season.teams.add(*self.teams)
        generate_fixtures(self.season)
        self.c = APIClient()
        self.c.force_authenticate(self.org)

    def test_disqualify_mid_season_walkovers_standings_and_knockout_exclusion(self):
        dq_team = self.teams[0]
        other = self.teams[1]

        # Play one match for dq_team with a real score first (should be preserved)
        played_match = self.season.matches.filter(
            home__in=[dq_team, other], away__in=[dq_team, other]
        ).first()
        if played_match.home_id == dq_team.id:
            played_match.home_goals, played_match.away_goals = 4, 0
        else:
            played_match.home_goals, played_match.away_goals = 0, 4
        played_match.save()

        # Disqualify dq_team via API while season is ongoing
        res = self.c.patch(f"/api/teams/{dq_team.id}/", {"is_disqualified": True}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()["is_disqualified"])

        # Played score is preserved
        played_match.refresh_from_db()
        self.assertEqual(played_match.status, "played")
        self.assertEqual(played_match.home_goals + played_match.away_goals, 4)

        # Remaining matches of dq_team are 3-0 walkovers for opponents
        remaining = self.season.matches.exclude(pk=played_match.pk).filter(
            home=dq_team
        ) | self.season.matches.exclude(pk=played_match.pk).filter(away=dq_team)
        self.assertEqual(remaining.count(), 2)
        for m in remaining:
            self.assertEqual(m.status, "played")
            if m.home_id == dq_team.id:
                self.assertEqual((m.home_goals, m.away_goals), (0, 3))
            else:
                self.assertEqual((m.home_goals, m.away_goals), (3, 0))

        # Standings keep played stats, drop dq_team to last place
        standings = compute_standings(self.season, include_logo=False)
        self.assertEqual(standings[-1]["team_id"], dq_team.id)
        self.assertTrue(standings[-1]["is_disqualified"])
        self.assertEqual(standings[-1]["points"], 3)

        # Finish remaining league matches and verify dq_team is excluded from knockouts
        for m in self.season.matches.filter(status="scheduled"):
            m.home_goals, m.away_goals = 1, 1
            m.save()
        end_season(self.season)

        with self.assertRaises(ValueError):
            setup_knockout(
                self.season,
                qualifying_teams=4,
                round_legs={"semi_final": 1, "final": 1},
            )

        stage = setup_knockout(
            self.season,
            qualifying_teams=2,
            round_legs={"final": 1},
        )
        entry_ids = set(stage.entries.values_list("team_id", flat=True))
        self.assertNotIn(dq_team.id, entry_ids)

        # Future season creation also excludes disqualified teams
        next_season = create_season(self.t)
        self.assertNotIn(dq_team, next_season.teams.all())

    def test_disqualify_in_knockout_advances_opponent(self):
        for m in self.season.matches.all():
            m.home_goals, m.away_goals = 1, 0
            m.save()
        end_season(self.season)
        stage = setup_knockout(
            self.season,
            qualifying_teams=4,
            round_legs={"semi_final": 1, "final": 1},
        )
        semi = KnockoutTie.objects.filter(stage=stage, round_type="semi_final").first()
        dq_team = semi.home
        opponent = semi.away

        res = self.c.patch(f"/api/teams/{dq_team.id}/", {"is_disqualified": True}, format="json")
        self.assertEqual(res.status_code, 200, res.content)

        semi.refresh_from_db()
        self.assertEqual(semi.winner_id, opponent.id)
        leg = semi.matches.first()
        self.assertEqual(leg.status, "played")
        self.assertEqual((leg.home_goals, leg.away_goals), (0, 3))

        final_tie = KnockoutTie.objects.get(stage=stage, round_type="final")
        self.assertIn(opponent.id, (final_tie.home_id, final_tie.away_id))

        # Reinstate / undo disqualification restores the knockout tie and leg
        res = self.c.patch(f"/api/teams/{dq_team.id}/", {"is_disqualified": False}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.json()["is_disqualified"])

        semi.refresh_from_db()
        self.assertIsNone(semi.winner_id)
        leg.refresh_from_db()
        self.assertEqual(leg.status, "scheduled")
        self.assertIsNone(leg.home_goals)
        self.assertIsNone(leg.away_goals)

        final_tie.refresh_from_db()
        self.assertIsNone(final_tie.home_id)
        self.assertIsNone(final_tie.away_id)

    def test_undo_disqualification_restores_walkover_matches_and_planned_knockout(self):
        dq_team = self.teams[0]
        other = self.teams[1]

        # Plan a knockout before finishing the league
        plan_knockout(self.season, qualifying_teams=2, round_legs={"final": 1})

        # Play one real 4-0 result for dq_team, and finish all matches NOT involving dq_team
        for m in self.season.matches.all():
            if m.home_id == dq_team.id and m.away_id == other.id:
                m.home_goals, m.away_goals = 4, 0
                m.save()
            elif m.away_id == dq_team.id and m.home_id == other.id:
                m.home_goals, m.away_goals = 0, 4
                m.save()
            elif dq_team.id not in (m.home_id, m.away_id):
                m.home_goals, m.away_goals = 1, 1
                m.save()

        # Disqualifying dq_team auto-awards its remaining 2 matches and finishes the season + builds knockout
        res = self.c.patch(f"/api/teams/{dq_team.id}/", {"is_disqualified": True}, format="json")
        self.assertEqual(res.status_code, 200)
        self.season.refresh_from_db()
        self.assertEqual(self.season.status, "finished")
        self.assertEqual(self.season.knockout_stage.status, "ongoing")

        # Undo disqualification restores the 2 walkover matches (leaving the real 4-0 intact) and reopens season
        res = self.c.patch(f"/api/teams/{dq_team.id}/", {"is_disqualified": False}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.json()["is_disqualified"])

        self.season.refresh_from_db()
        self.assertEqual(self.season.status, "ongoing")
        stage = KnockoutStage.objects.get(season=self.season)
        self.assertEqual(stage.status, "planned")
        self.assertEqual(stage.ties.count(), 0)

        dq_matches = self.season.matches.filter(home=dq_team) | self.season.matches.filter(away=dq_team)
        played = dq_matches.filter(status="played")
        scheduled = dq_matches.filter(status="scheduled")
        self.assertEqual(played.count(), 1)
        self.assertEqual(played.first().home_goals + played.first().away_goals, 4)
        self.assertEqual(scheduled.count(), 2)
