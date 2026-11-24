import { useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import { api, useApi } from "../api.js";
import MatchRow from "../components/MatchRow.jsx";
import ScoreEditor from "../components/ScoreEditor.jsx";
import { useAuth } from "../auth.jsx";
import { Empty, ErrorBox, Notice, Spinner } from "../components/ui.jsx";

const LABEL = "eyebrow mb-2 block";

export default function Fixtures() {
  const { tid, sid } = useParams();
  const { user } = useAuth();

  const { data, loading, error, reload } = useApi(() => api.fixtures(sid), [sid]);

  const [selectedRound, setSelectedRound] = useState(null); // null = default, "all" = every round
  const [statusFilter, setStatusFilter] = useState("all"); // "all" | "unfinished" | "finished"
  const [selectedTeam, setSelectedTeam] = useState("all");
  const [venueFilter, setVenueFilter] = useState("all");
  const [outcomeFilter, setOutcomeFilter] = useState("all"); // "all" | "win" | "draw" | "loss" | "high_scoring" | "clean_sheet"
  const [searchQuery, setSearchQuery] = useState("");
  const [sortOrder, setSortOrder] = useState("asc"); // "asc" | "desc" for rounds
  const [notice, setNotice] = useState(null);

  // Overall match metrics
  const totalMatches = data?.length || 0;
  const totalUnplayed = useMemo(() => (data || []).filter((m) => m.status !== "played").length, [data]);
  const totalPlayed = totalMatches - totalUnplayed;

  // Matches grouped by round
  const rounds = useMemo(() => {
    const map = new Map();
    (data || []).forEach((match) => {
      if (!map.has(match.round)) map.set(match.round, []);
      map.get(match.round).push(match);
    });
    const sorted = [...map.entries()].sort((a, b) => a[0] - b[0]);
    return sortOrder === "desc" ? sorted.reverse() : sorted;
  }, [data, sortOrder]);

  // Played count per round, shared by mobile and desktop selectors
  const roundItems = useMemo(
    () =>
      rounds.map(([round, matches]) => ({
        round,
        total: matches.length,
        played: matches.filter((m) => m.status === "played").length,
        unplayed: matches.filter((m) => m.status !== "played").length,
      })),
    [rounds]
  );

  // Unique teams in the fixtures
  const teams = useMemo(() => {
    const map = new Map();
    (data || []).forEach((m) => {
      if (m.home?.id) map.set(m.home.id, m.home);
      if (m.away?.id) map.set(m.away.id, m.away);
    });
    return [...map.values()].sort((a, b) => a.player_name.localeCompare(b.player_name));
  }, [data]);

  // First round with unfinished matches, else the last round
  const defaultRound = useMemo(() => {
    const firstOpen = (rounds || []).find(([, ms]) => ms.some((m) => m.status !== "played"));
    return firstOpen ? firstOpen[0] : rounds.length ? rounds[rounds.length - 1][0] : null;
  }, [rounds]);

  const showAll = selectedRound === "all";
  const currentRound = showAll ? null : selectedRound ?? defaultRound;

  // Active filter count (excluding default round)
  const activeFiltersCount = useMemo(() => {
    let count = 0;
    if (statusFilter !== "all") count++;
    if (selectedTeam !== "all") count++;
    if (venueFilter !== "all") count++;
    if (outcomeFilter !== "all") count++;
    if (searchQuery.trim()) count++;
    if (selectedRound === "all") count++;
    return count;
  }, [statusFilter, selectedTeam, venueFilter, outcomeFilter, searchQuery, selectedRound]);

  const filteredMatches = useMemo(() => {
    const pool = showAll ? data || [] : rounds.find(([r]) => r === currentRound)?.[1] || [];

    return pool.filter((m) => {
      // 1. Status Filter
      if (statusFilter === "finished" && m.status !== "played") return false;
      if (statusFilter === "unfinished" && m.status === "played") return false;

      // 2. Team and Venue Filter
      if (selectedTeam !== "all") {
        const id = Number(selectedTeam);
        if (venueFilter === "home" && m.home?.id !== id) return false;
        if (venueFilter === "away" && m.away?.id !== id) return false;
        if (venueFilter === "all" && m.home?.id !== id && m.away?.id !== id) return false;

        // Team-specific match outcome filter
        if (outcomeFilter !== "all") {
          if (m.status !== "played") return false;
          const isHome = m.home?.id === id;
          const myGoals = isHome ? m.home_goals : m.away_goals;
          const oppGoals = isHome ? m.away_goals : m.home_goals;
          if (outcomeFilter === "win" && myGoals <= oppGoals) return false;
          if (outcomeFilter === "draw" && myGoals !== oppGoals) return false;
          if (outcomeFilter === "loss" && myGoals >= oppGoals) return false;
        }
      } else {
        // Global outcome filter when no single team is selected
        if (outcomeFilter === "draw") {
          if (m.status !== "played" || m.home_goals !== m.away_goals) return false;
        } else if (outcomeFilter === "high_scoring") {
          if (m.status !== "played" || (m.home_goals + m.away_goals) < 4) return false;
        } else if (outcomeFilter === "clean_sheet") {
          if (m.status !== "played" || (m.home_goals !== 0 && m.away_goals !== 0)) return false;
        }
      }

      // 3. Search Query Filter (player name or club name)
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase().trim();
        const homePlayer = m.home?.player_name?.toLowerCase() || "";
        const homeClub = m.home?.club_name?.toLowerCase() || "";
        const awayPlayer = m.away?.player_name?.toLowerCase() || "";
        const awayClub = m.away?.club_name?.toLowerCase() || "";
        if (
          !homePlayer.includes(q) &&
          !homeClub.includes(q) &&
          !awayPlayer.includes(q) &&
          !awayClub.includes(q)
        ) {
          return false;
        }
      }

      return true;
    });
  }, [data, rounds, currentRound, showAll, statusFilter, selectedTeam, venueFilter, outcomeFilter, searchQuery]);

  if (loading) return <Spinner />;
  if (error) return <ErrorBox error={error} />;
  if (rounds.length === 0) return <Empty>No fixtures yet. Staff need to generate them.</Empty>;

  const playedMatches = filteredMatches.filter((m) => m.status === "played").length;

  const resetFilters = () => {
    setStatusFilter("all");
    setSelectedTeam("all");
    setVenueFilter("all");
    setOutcomeFilter("all");
    setSearchQuery("");
    setSelectedRound(null);
  };

  const jumpToNextUnplayed = () => {
    const nextRound = roundItems.find((r) => r.unplayed > 0);
    if (nextRound) {
      setSelectedRound(nextRound.round);
    }
  };

  const chipClass = (active) =>
    `shrink-0 border px-3 py-2 text-xs font-medium uppercase tracking-[0.12em] transition-colors ${
      active ? "border-gold bg-gold text-ink" : "border-smoke/20 text-smoke/70 hover:border-gold"
    }`;
  const listClass = (active) =>
    `flex w-full items-center justify-between border px-3 py-3 text-left transition-colors ${
      active ? "border-gold bg-gold/10 text-gold" : "border-smoke/10 text-smoke/70 hover:border-gold/50"
    }`;

  const selectedTeamName = teams.find((t) => t.id === Number(selectedTeam))?.player_name;

  return (
    <div className="space-y-5">
      <Notice notice={notice} />

      {/* Primary Status Quick-Filter Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setStatusFilter("all")}
            className={`border px-3.5 py-1.5 text-xs font-medium uppercase tracking-[0.12em] transition-colors ${
              statusFilter === "all"
                ? "border-gold bg-gold text-ink font-semibold"
                : "border-smoke/15 bg-smoke/5 text-smoke/70 hover:border-smoke/40"
            }`}
          >
            All matches <span className="opacity-70">({totalMatches})</span>
          </button>
          <button
            type="button"
            onClick={() => setStatusFilter("unfinished")}
            className={`border px-3.5 py-1.5 text-xs font-medium uppercase tracking-[0.12em] transition-colors ${
              statusFilter === "unfinished"
                ? "border-gold bg-gold text-ink font-semibold"
                : "border-smoke/15 bg-smoke/5 text-smoke/70 hover:border-gold/60"
            }`}
          >
            Unplayed matches{" "}
            <span
              className={`inline-block rounded-xs px-1.5 py-0.2 text-[10px] font-bold ${
                statusFilter === "unfinished" ? "bg-ink text-gold" : "bg-gold/20 text-gold"
              }`}
            >
              {totalUnplayed}
            </span>
          </button>
          <button
            type="button"
            onClick={() => setStatusFilter("finished")}
            className={`border px-3.5 py-1.5 text-xs font-medium uppercase tracking-[0.12em] transition-colors ${
              statusFilter === "finished"
                ? "border-gold bg-gold text-ink font-semibold"
                : "border-smoke/15 bg-smoke/5 text-smoke/70 hover:border-smoke/40"
            }`}
          >
            Finished matches <span className="opacity-70">({totalPlayed})</span>
          </button>
        </div>

        {totalUnplayed > 0 && (
          <button
            type="button"
            onClick={jumpToNextUnplayed}
            className="flex items-center gap-1.5 border border-gold/40 bg-gold/10 px-3 py-1.5 text-xs font-medium text-gold transition-colors hover:bg-gold/20"
          >
            <span>⚡ Jump to next unplayed</span>
          </button>
        )}
      </div>

      {/* Advanced Filters Panel */}
      <div className="card space-y-4 p-4">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {/* Search Box */}
          <div>
            <label htmlFor="f-search" className={LABEL}>Search player / club</label>
            <div className="relative">
              <input
                id="f-search"
                type="text"
                className="input pr-8"
                placeholder="e.g. Barca, Ahmed..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={() => setSearchQuery("")}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-sm text-smoke/40 hover:text-smoke"
                  aria-label="Clear search"
                >
                  ✕
                </button>
              )}
            </div>
          </div>

          {/* Team Dropdown */}
          <div>
            <label htmlFor="f-team" className={LABEL}>Select team</label>
            <select
              id="f-team"
              className="input"
              value={selectedTeam}
              onChange={(e) => {
                setSelectedTeam(e.target.value);
                if (e.target.value === "all") {
                  setVenueFilter("all");
                  if (outcomeFilter === "win" || outcomeFilter === "loss") {
                    setOutcomeFilter("all");
                  }
                }
              }}
            >
              <option value="all">All teams</option>
              {teams.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.player_name} ({t.club_name})
                </option>
              ))}
            </select>
          </div>

          {/* Team Position / Venue */}
          <div>
            <label htmlFor="f-venue" className={LABEL}>Team position</label>
            <select
              id="f-venue"
              className="input"
              value={venueFilter}
              onChange={(e) => setVenueFilter(e.target.value)}
              disabled={selectedTeam === "all"}
            >
              <option value="all">All (Home & Away)</option>
              <option value="home">Home matches only</option>
              <option value="away">Away matches only</option>
            </select>
          </div>

          {/* Match Outcome Filter */}
          <div>
            <label htmlFor="f-outcome" className={LABEL}>
              {selectedTeam !== "all" ? "Match outcome" : "Result type"}
            </label>
            <select
              id="f-outcome"
              className="input"
              value={outcomeFilter}
              onChange={(e) => setOutcomeFilter(e.target.value)}
            >
              <option value="all">All results</option>
              {selectedTeam !== "all" ? (
                <>
                  <option value="win">Wins only</option>
                  <option value="draw">Draws only</option>
                  <option value="loss">Losses only</option>
                </>
              ) : (
                <>
                  <option value="draw">Draw matches</option>
                  <option value="high_scoring">High-scoring (4+ goals)</option>
                  <option value="clean_sheet">Clean sheets (0 conceded)</option>
                </>
              )}
            </select>
          </div>
        </div>

        {/* Active Filter Tags & Reset */}
        {activeFiltersCount > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-smoke/10 pt-3 text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-smoke/50 font-medium">Active filters:</span>

              {statusFilter !== "all" && (
                <span className="inline-flex items-center gap-1 border border-gold/40 bg-gold/10 px-2 py-0.5 text-gold">
                  Status: {statusFilter === "unfinished" ? "Unplayed" : "Finished"}
                  <button type="button" onClick={() => setStatusFilter("all")} className="hover:text-smoke">✕</button>
                </span>
              )}

              {selectedTeam !== "all" && (
                <span className="inline-flex items-center gap-1 border border-gold/40 bg-gold/10 px-2 py-0.5 text-gold">
                  Team: {selectedTeamName}
                  <button type="button" onClick={() => { setSelectedTeam("all"); setVenueFilter("all"); }} className="hover:text-smoke">✕</button>
                </span>
              )}

              {venueFilter !== "all" && (
                <span className="inline-flex items-center gap-1 border border-gold/40 bg-gold/10 px-2 py-0.5 text-gold">
                  Venue: {venueFilter === "home" ? "Home" : "Away"}
                  <button type="button" onClick={() => setVenueFilter("all")} className="hover:text-smoke">✕</button>
                </span>
              )}

              {outcomeFilter !== "all" && (
                <span className="inline-flex items-center gap-1 border border-gold/40 bg-gold/10 px-2 py-0.5 text-gold">
                  Outcome: {outcomeFilter.replace("_", " ")}
                  <button type="button" onClick={() => setOutcomeFilter("all")} className="hover:text-smoke">✕</button>
                </span>
              )}

              {searchQuery.trim() && (
                <span className="inline-flex items-center gap-1 border border-gold/40 bg-gold/10 px-2 py-0.5 text-gold">
                  Search: &ldquo;{searchQuery}&rdquo;
                  <button type="button" onClick={() => setSearchQuery("")} className="hover:text-smoke">✕</button>
                </span>
              )}

              {showAll && (
                <span className="inline-flex items-center gap-1 border border-gold/40 bg-gold/10 px-2 py-0.5 text-gold">
                  Rounds: All
                  <button type="button" onClick={() => setSelectedRound(null)} className="hover:text-smoke">✕</button>
                </span>
              )}
            </div>

            <button
              type="button"
              onClick={resetFilters}
              className="text-xs text-smoke/50 hover:text-gold transition-colors underline underline-offset-2"
            >
              Clear all filters ({activeFiltersCount})
            </button>
          </div>
        )}
      </div>

      {/* Round list + matches */}
      <div className="grid gap-4 md:grid-cols-[210px_minmax(0,1fr)]">
        <aside className="card min-w-0 p-3">
          <div className="mb-3 hidden items-center justify-between md:flex">
            <h2 className="eyebrow">Rounds</h2>
            <button
              type="button"
              onClick={() => setSortOrder((o) => (o === "asc" ? "desc" : "asc"))}
              className="text-[11px] text-smoke/50 hover:text-gold transition-colors"
              title="Toggle round order"
            >
              {sortOrder === "asc" ? "1 → N" : "N → 1"}
            </button>
          </div>

          {/* Mobile: horizontal chips */}
          <div className="flex gap-2 overflow-x-auto pb-1 md:hidden">
            <button onClick={() => setSelectedRound("all")} className={chipClass(showAll)}>
              All
            </button>
            {roundItems.map(({ round, played, total, unplayed }) => (
              <button
                key={round}
                onClick={() => setSelectedRound(round)}
                className={chipClass(!showAll && round === currentRound)}
              >
                R{round} <span className="opacity-70">{played}/{total}</span>
                {unplayed > 0 && <span className="ml-1 text-[10px] text-gold">•</span>}
              </button>
            ))}
          </div>

          {/* Desktop: vertical list */}
          <div className="hidden max-h-130 space-y-2 overflow-y-auto pr-1 md:block">
            <button onClick={() => setSelectedRound("all")} className={listClass(showAll)}>
              <span className="text-sm font-medium">All rounds</span>
              <span className="text-xs text-smoke/50">{totalPlayed}/{totalMatches}</span>
            </button>
            {roundItems.map(({ round, played, total, unplayed }) => (
              <button
                key={round}
                onClick={() => setSelectedRound(round)}
                className={listClass(!showAll && round === currentRound)}
              >
                <div className="flex items-center gap-1.5">
                  <span className="text-sm font-medium">Round {round}</span>
                  {unplayed > 0 && (
                    <span className="inline-block h-1.5 w-1.5 rounded-full bg-gold" title={`${unplayed} unplayed`} />
                  )}
                </div>
                <span className={`text-xs ${played === total ? "text-gold" : "text-smoke/50"}`}>
                  {played}/{total}
                </span>
              </button>
            ))}
          </div>
        </aside>

        <section className="min-w-0">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="font-display text-3xl">
                {showAll ? "All rounds" : `Round ${currentRound}`}
              </h2>
              <p className="text-xs text-smoke/50">
                {filteredMatches.length} matches showing · {playedMatches} finished
                {filteredMatches.length - playedMatches > 0 && (
                  <span className="text-gold ml-1 font-medium">
                    ({filteredMatches.length - playedMatches} unplayed)
                  </span>
                )}
              </p>
            </div>
            {activeFiltersCount > 0 && (
              <button onClick={resetFilters} className="btn btn-ghost btn-sm">
                Reset filters
              </button>
            )}
          </div>

          {filteredMatches.length === 0 ? (
            <div className="card p-8 text-center">
              <p className="font-medium">No matches found</p>
              <p className="mt-1 text-sm text-smoke/50">
                Try loosening your search or clearing active filters.
              </p>
              <button onClick={resetFilters} className="btn btn-ghost btn-sm mt-3">
                Clear all filters
              </button>
            </div>
          ) : (
            <div className="card divide-y divide-smoke/5">
              {filteredMatches.map((match) => (
                <div key={match.id}>
                  <MatchRow match={match} tid={tid} highlightTeamId={selectedTeam !== "all" ? Number(selectedTeam) : null} />
                  {user && (
                    <ScoreEditor
                      key={`${match.id}-${match.home_goals}-${match.away_goals}`}
                      match={match}
                      onSaved={(result) => {
                        reload();
                        if (result?.knockout_created) {
                          setNotice({
                            type: "ok",
                            text: "That was the last league match. The season has ended and the knockout fixtures were created.",
                          });
                        }
                      }}
                    />
                  )}
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
