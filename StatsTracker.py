"""Basketball Stats Tracker (MVP) — Streamlit

Why Streamlit?
- You know Python best
- Runs in a browser (tablet/laptop friendly)
- Quick UI with minimal boilerplate

Run:
  pip install streamlit pandas
  streamlit run app.py

Notes:
- This MVP logs events (player + action). Stats are derived from the event log.
- Includes Undo and CSV exports (events + player stats).
- Start small: 2M/2X/3M/3X/TO. Extend later (FT, rebounds, assists, etc.).
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Dict, List, Optional
import json
import os
import time

import pandas as pd
import streamlit as st

# ----------------------------
# Domain model
# ----------------------------

ACTIONS = {
    "2PT MADE": {"pts": 2, "fgm": 1, "fga": 1, "fg2m": 1, "fg2a": 1},
    "2PT MISS": {"pts": 0, "fgm": 0, "fga": 1, "fg2m": 0, "fg2a": 1},
    "3PT MADE": {"pts": 3, "fgm": 1, "fga": 1, "fg3m": 1, "fg3a": 1},
    "3PT MISS": {"pts": 0, "fgm": 0, "fga": 1, "fg3m": 0, "fg3a": 1},
    "TURNOVER": {"pts": 0, "tov": 1},
}


@dataclass(frozen=True)
class Player:
    id: str
    name: str
    nickname: str
    number: str
    team_id: str


@dataclass(frozen=True)
class Team:
    id: str
    name: str


@dataclass
class Event:
    ts_iso: str  # Timer display (MM:SS format)
    period: int
    team_id: str
    player_id: str
    action: str


@dataclass
class StoredPlayer:
    """Player stored in database (without team_id, as they're not always on a team)"""
    id: str
    name: str
    nickname: str
    number: str


# ----------------------------
# Database functions (Player persistence)
# ----------------------------

PLAYERS_DB_FILE = "players_db.json"


def load_players_db() -> Dict[str, StoredPlayer]:
    """Load all players from JSON database."""
    if not os.path.exists(PLAYERS_DB_FILE):
        return {}
    try:
        with open(PLAYERS_DB_FILE, "r") as f:
            data = json.load(f)
            return {pid: StoredPlayer(**p) for pid, p in data.items()}
    except Exception as e:
        st.error(f"Error loading players database: {e}")
        return {}


def save_players_db(players: Dict[str, StoredPlayer]) -> None:
    """Save all players to JSON database."""
    try:
        with open(PLAYERS_DB_FILE, "w") as f:
            data = {pid: asdict(p) for pid, p in players.items()}
            json.dump(data, f, indent=2)
    except Exception as e:
        st.error(f"Error saving players database: {e}")


def add_player_to_db(name: str, number: str, nickname: str = "") -> Optional[str]:
    """Add a new player to the database and return their ID."""
    if not name.strip():
        return None
    
    db_players = load_players_db()
    pid = _make_id("player", f"{name}:{number}")
    
    # Check if player already exists
    if pid in db_players:
        return pid
    
    # Use first word of name as fallback nickname
    first_name = name.strip().split()[0]
    final_nickname = nickname.strip() or first_name
    
    db_players[pid] = StoredPlayer(id=pid, name=name.strip(), nickname=final_nickname, number=number.strip())
    save_players_db(db_players)
    return pid


def delete_player_from_db(player_id: str) -> None:
    """Delete a player from the database."""
    db_players = load_players_db()
    if player_id in db_players:
        del db_players[player_id]
        save_players_db(db_players)


# ----------------------------
# Helpers
# ----------------------------

def _init_state() -> None:
    if "teams" not in st.session_state:
        st.session_state.teams: Dict[str, Team] = {}
    if "players" not in st.session_state:
        st.session_state.players: Dict[str, Player] = {}
    if "events" not in st.session_state:
        st.session_state.events: List[Event] = []
    if "period" not in st.session_state:
        st.session_state.period = 1
    if "period_length_minutes" not in st.session_state:
        st.session_state.period_length_minutes = 10
    if "timer_running" not in st.session_state:
        st.session_state.timer_running = False
    if "timer_paused" not in st.session_state:
        st.session_state.timer_paused = False
    if "timer_start_time" not in st.session_state:
        st.session_state.timer_start_time = None
    if "timer_pause_time" not in st.session_state:
        st.session_state.timer_pause_time = None
    if "timer_time_elapsed" not in st.session_state:
        st.session_state.timer_time_elapsed = 0
    if "timer_total_paused" not in st.session_state:
        st.session_state.timer_total_paused = 0.0
    if "team_colors" not in st.session_state:
        st.session_state.team_colors: Dict[str, str] = {}
    if "pnum" not in st.session_state:
        st.session_state.pnum = ""
    if "pname" not in st.session_state:
        st.session_state.pname = ""
    if "pnick" not in st.session_state:
        st.session_state.pnick = ""
    if "temp_pnum" not in st.session_state:
        st.session_state.temp_pnum = ""
    if "temp_pname" not in st.session_state:
        st.session_state.temp_pname = ""
    if "temp_pnick" not in st.session_state:
        st.session_state.temp_pnick = ""


def _make_id(prefix: str, name: str) -> str:
    # Simple deterministic-ish id generator
    safe = "".join(ch.lower() for ch in name.strip() if ch.isalnum())
    return f"{prefix}_{safe}_{abs(hash(name)) % 10_000}"


def compute_player_stats(players: Dict[str, Player], events: List[Event]) -> pd.DataFrame:
    # Start with zeros for all players
    rows = []
    for p in players.values():
        rows.append(
            {
                "player_id": p.id,
                "team_id": p.team_id,
                "#": p.number,
                "Player": p.name,
                "PTS": 0,
                "FGM": 0,
                "FGA": 0,
                "3PM": 0,
                "3PA": 0,
                "2PM": 0,
                "2PA": 0,
                "TOV": 0,
            }
        )

    df = pd.DataFrame(rows)

    if not events:
        # Add percentages cleanly
        df["FG%"] = 0.0
        df["3P%"] = 0.0
        df["2P%"] = 0.0
        return df

    # Aggregate from events
    agg: Dict[str, Dict[str, int]] = {} # dictionary of players and dictionaries of their stats
    for e in events:
        if e.action not in ACTIONS:
            continue
        if e.player_id not in agg:
            agg[e.player_id] = {k: 0 for k in ["pts", "fgm", "fga", "fg3m", "fg3a", "fg2m", "fg2a", "tov"]}
        contrib = ACTIONS[e.action]
        for k, v in contrib.items(): # k is the stat, v is the value to add
            agg[e.player_id][k] = agg[e.player_id].get(k, 0) + int(v) # add action value to current value, get(k,0) is to make it zero if there is no current value yet

    # Apply to dataframe
    for pid, s in agg.items(): # pid is the player id, s is the stats dictionary
        mask = df["player_id"] == pid
        df.loc[mask, "PTS"] += s.get("pts", 0)
        df.loc[mask, "FGM"] += s.get("fgm", 0)
        df.loc[mask, "FGA"] += s.get("fga", 0)
        df.loc[mask, "3PM"] += s.get("fg3m", 0)
        df.loc[mask, "3PA"] += s.get("fg3a", 0)
        df.loc[mask, "2PM"] += s.get("fg2m", 0)
        df.loc[mask, "2PA"] += s.get("fg2a", 0)
        df.loc[mask, "TOV"] += s.get("tov", 0)

    # Percentages
    def pct(m, a):
        return (m / a * 100.0) if a else 0.0

    df["FG%"] = [pct(m, a) for m, a in zip(df["FGM"], df["FGA"])]
    df["3P%"] = [pct(m, a) for m, a in zip(df["3PM"], df["3PA"])]
    df["2P%"] = [pct(m, a) for m, a in zip(df["2PM"], df["2PA"])]

    return df


def compute_team_score(team_id: str, events: List[Event]) -> int:
    pts = 0
    for e in events:
        if e.team_id != team_id:
            continue
        pts += int(ACTIONS.get(e.action, {}).get("pts", 0))
    return pts


def events_to_df(events: List[Event], players: Dict[str, Player], teams: Dict[str, Team]) -> pd.DataFrame:
    rows = []
    for e in events:
        p = players.get(e.player_id)
        t = teams.get(e.team_id)
        rows.append(
            {
                "time": e.ts_iso,
                "period": e.period,
                "team": t.name if t else e.team_id,
                "player": f"#{p.number} {p.name}" if p else e.player_id,
                "action": e.action,
            }
        )
    return pd.DataFrame(rows)


def log_event(team_id: str, player_id: str, action: str) -> None:
    # Get current timer display
    minutes, seconds, remaining = get_timer_display()
    timer_str = f"{minutes:02d}:{seconds:02d}"
    
    st.session_state.events.append(
        Event(
            ts_iso=timer_str,
            period=int(st.session_state.period),
            team_id=team_id,
            player_id=player_id,
            action=action,
        )
    )
    # Unselect action after logging
    st.session_state["selected_action"] = None


def undo_last() -> None:
    if st.session_state.events:
        st.session_state.events.pop()


def start_timer() -> None:
    st.session_state.timer_running = True
    st.session_state.timer_paused = False
    st.session_state.timer_start_time = time.time()
    st.session_state.timer_pause_time = None
    st.session_state.timer_time_elapsed = 0
    st.session_state.timer_total_paused = 0.0


def pause_timer() -> None:
    if not st.session_state.timer_running or st.session_state.timer_paused:
        return
    st.session_state.timer_paused = True
    st.session_state.timer_pause_time = time.time()


def resume_timer() -> None:
    if st.session_state.timer_paused and st.session_state.timer_pause_time:
        elapsed_pause = time.time() - st.session_state.timer_pause_time
        st.session_state.timer_total_paused += elapsed_pause
        st.session_state.timer_paused = False
        st.session_state.timer_pause_time = None


def stop_timer() -> None:
    st.session_state.timer_running = False
    st.session_state.timer_paused = False
    st.session_state.timer_start_time = None
    st.session_state.timer_pause_time = None
    st.session_state.timer_time_elapsed = 0
    st.session_state.timer_total_paused = 0.0


def reset_timer() -> None:
    # Reset timer to initial state (stopped and at 0)
    st.session_state.timer_running = False
    st.session_state.timer_paused = False
    st.session_state.timer_start_time = None
    st.session_state.timer_pause_time = None
    st.session_state.timer_time_elapsed = 0
    st.session_state.timer_total_paused = 0.0


def get_timer_display() -> tuple[int, int, int]:
    """Return (minutes, seconds, remaining_time) for display"""
    period_seconds = st.session_state.period_length_minutes * 60

    elapsed = st.session_state.timer_time_elapsed

    if st.session_state.timer_running and st.session_state.timer_start_time:
        if st.session_state.timer_paused and st.session_state.timer_pause_time:
            # Frozen at pause moment
            elapsed = st.session_state.timer_pause_time - st.session_state.timer_start_time - st.session_state.timer_total_paused
        else:
            elapsed = time.time() - st.session_state.timer_start_time - st.session_state.timer_total_paused
        st.session_state.timer_time_elapsed = max(0.0, elapsed)

    remaining = max(0, period_seconds - st.session_state.timer_time_elapsed)
    minutes = int(remaining // 60)
    seconds = int(remaining % 60)
    
    return minutes, seconds, remaining


# ----------------------------
# UI
# ----------------------------

st.set_page_config(page_title="Basketball Stats Tracker (TheRealMVP)", layout="wide")

_init_state()

st.title("🏀 Basketball Stats Tracker (TheRealMVP)")
with st.sidebar:
    st.header("Setup")

    c1, c2 = st.columns(2)

    with c1:
        team_a_name = st.text_input("Team A name", value="Beli", key = "team_a_name")
        team_a_color = st.color_picker("Team A color", value="#FFFFFF", key="team_a_color")
    with c2:
        team_b_name = st.text_input("Team B name", value="Črni", key="team_b_name")
        team_b_color = st.color_picker("Team B color", value="#000000", key="team_b_color")

    if st.button("Create / Reset Game", type="primary"):
        st.session_state.teams = {}
        st.session_state.players = {}
        st.session_state.events = []
        st.session_state.period = 1
        st.session_state.team_colors = {}

        ta = Team(id=_make_id("team", team_a_name), name=team_a_name)
        tb = Team(id=_make_id("team", team_b_name), name=team_b_name)
        st.session_state.teams[ta.id] = ta
        st.session_state.teams[tb.id] = tb
        st.session_state.team_colors[ta.id] = team_a_color
        st.session_state.team_colors[tb.id] = team_b_color

    st.divider()

    st.header("Add players")

    if st.session_state.teams:
        team_options = {t.name: t.id for t in st.session_state.teams.values()}
        team_sel_name = st.selectbox("Team", options=list(team_options.keys()))
        team_sel_id = team_options[team_sel_name]

        # Load available players from database
        db_players = load_players_db()
        
        if db_players:
            st.subheader("From saved players:")
            # Sort players by jersey number, then by name
            sorted_players = sorted(db_players.items(), key=lambda x: (int(x[1].number) if x[1].number.isdigit() else 999, x[1].name))
            player_options = {f"#{p.number} {p.name}": pid for pid, p in sorted_players}
            selected_player = st.selectbox("Select saved player", options=list(player_options.keys()), key="saved_player_select")
            
            if st.button("Add saved player to team"):
                selected_pid = player_options[selected_player]
                db_player = db_players[selected_pid]
                # Use the persistent player id so it stays consistent across games
                st.session_state.players[selected_pid] = Player(
                    id=selected_pid,
                    name=db_player.name,
                    nickname=db_player.nickname,
                    number=db_player.number,
                    team_id=team_sel_id
                )
                st.success(f"Added {db_player.name} to {team_sel_name}!")
        
        st.subheader("Or create new player:")
        st.text_input("Jersey #", key="pnum")
        st.text_input("Player name", key="pname")
        st.text_input("Nickname (optional)", key="pnick")

        st.write(f"Adding player: {st.session_state.temp_pnum}, {st.session_state.temp_pname}, {st.session_state.temp_pnick}")

        def clear_player_inputs():
            st.session_state.temp_pnum = st.session_state.pnum
            st.session_state.pnum = ""
            st.session_state.temp_pname = st.session_state.pname
            st.session_state.pname = ""
            st.session_state.temp_pnick = st.session_state.pnick
            st.session_state.pnick = ""
        
        if st.button("Add new player", on_click=clear_player_inputs): 
            if st.session_state.temp_pnum.strip() and st.session_state.temp_pname.strip():
                db_pid = add_player_to_db(st.session_state.temp_pname, st.session_state.temp_pnum, st.session_state.temp_pnick)
                # Use the persistent db player id so it remains stable across games
                st.session_state.players[db_pid] = Player(
                    id=db_pid,
                    name=st.session_state.temp_pname.strip(),
                    nickname=st.session_state.temp_pnick.strip(),
                    number=st.session_state.temp_pnum.strip(),
                    team_id=team_sel_id
                )
                st.success("Player added and saved to database!")
                st.session_state.temp_pnum=""
                st.session_state.temp_pname=""
                st.session_state.temp_pnick=""
            else:
                st.warning("Enter a player name.")
    else:
        st.info("Create/reset the game first.")

    st.divider()
    st.header("Game controls")

    st.session_state.period = st.number_input("Period", min_value=1, max_value=10, value=int(st.session_state.period), step=1)
    
    st.session_state.period_length_minutes = st.number_input("Period length (minutes)", min_value=1, max_value=60, value=int(st.session_state.period_length_minutes), step=1)

    colu1, colu2, colu3 = st.columns(3)
    with colu1:
        if st.button("Undo last event"):
            undo_last()
    with colu2:
        if st.button("Clear events"):
            st.session_state.events = []
    with colu3:
        if st.button("Reset timer"):
            reset_timer()

    st.divider()
    st.header("Export")
    
    # Generate export data
    ev_df = events_to_df(st.session_state.events, st.session_state.players, st.session_state.teams)
    stats_df = compute_player_stats(st.session_state.players, st.session_state.events)
    
    # Only add Team column if we have team_id column (i.e., there are players)
    if not stats_df.empty and "team_id" in stats_df.columns:
        team_name_by_id = {t.id: t.name for t in st.session_state.teams.values()}
        stats_df.insert(1, "Team", stats_df["team_id"].map(team_name_by_id))
        display_cols = ["Team", "#", "Player", "PTS", "FGM", "FGA", "FG%", "2PM", "2PA", "2P%", "3PM", "3PA", "3P%", "TOV"]
    else:
        display_cols = ["#", "Player", "PTS", "FGM", "FGA", "FG%", "2PM", "2PA", "2P%", "3PM", "3PA", "3P%", "TOV"]
    
    # Events CSV
    if not ev_df.empty:
        csv_events = ev_df.to_csv(index=False).encode("utf-8")
        st.download_button(
            "Download events_playbyplay.csv",
            data=csv_events,
            file_name="events_playbyplay.csv",
            mime="text/csv",
            width='stretch',
        )

    # Player stats CSV
    if not stats_df.empty:
        # Filter display_cols to only include columns that exist
        available_cols = [col for col in display_cols if col in stats_df.columns]
        csv_stats = stats_df[available_cols].to_csv(index=False).encode("utf-8")
        st.download_button(
            "Download player_stats.csv",
            data=csv_stats,
            file_name="player_stats.csv",
            mime="text/csv",
            width='stretch',
        )

    # Simple JSON export (events)
    if st.session_state.events:
        json_rows = [e.__dict__ for e in st.session_state.events]
        json_str = pd.Series([json_rows]).to_json(orient="records")
        st.download_button(
            "Download game_events.json",
            data=json_str.encode("utf-8"),
            file_name="game_events.json",
            mime="application/json",
            width='stretch',
        )

    st.divider()
    st.header("Manage players database")
    
    db_players = load_players_db()
    
    if db_players:
        st.subheader("Saved players:")
        for pid, p in sorted(db_players.items(), key=lambda x: (x[1].name, x[1].number)):
            col1, col2, col3 = st.columns([2, 1, 0.8])
            with col1:
                st.write(f"#{p.number} {p.name}")
            with col3:
                if st.button("Delete", key=f"del_{pid}"):
                    delete_player_from_db(pid)
                    st.success("Player deleted!")
                    st.rerun()
    else:
        st.info("No saved players yet. Create one above!")


if not st.session_state.teams:
    st.stop()

teams = sorted(list(st.session_state.teams.values()), key=lambda t: t.name)  # Sort by name for consistency

# Build roster by team
players_by_team: Dict[str, List[Player]] = {t.id: [] for t in teams}
for p in st.session_state.players.values():
    players_by_team.setdefault(p.team_id, []).append(p)
for tid in players_by_team:
    players_by_team[tid].sort(key=lambda x: (int(x.number) if x.number.isdigit() else 999, x.name))

# Main 3-column layout: Team A | Timer & Actions | Team B
left_team, center, right_team = st.columns([1, 0.8, 1], gap="medium")

team_a_color = st.session_state.team_colors.get(teams[0].id, "#FF6B6B")
team_b_color = st.session_state.team_colors.get(teams[1].id, "#4ECDC4") if len(teams) > 1 else "#FF6B6B"

# LEFT: Team A
with left_team:
    if len(teams) > 0:
        t = teams[0]
        st.markdown(f"<div style='border-left: 5px solid {team_a_color}; padding-left: 10px;'><h3>{t.name}</h3></div>", unsafe_allow_html=True)
        score = compute_team_score(t.id, st.session_state.events)
        st.metric("Score", score)

        roster = players_by_team.get(t.id, [])
        if not roster:
            st.info("No players yet.")
        else:
            per_row = 2
            for r in range(0, len(roster), per_row):
                row_players = roster[r : r + per_row]
                btn_cols = st.columns(per_row)
                for j in range(per_row):
                    if j >= len(row_players):
                        btn_cols[j].empty()
                        continue
                    p = row_players[j]
                    label = f"#{p.number} {p.name}" if p.number else p.name
                    if btn_cols[j].button(label, width='stretch', key=f"pbtn_{p.id}"):
                        selected_action = st.session_state.get("selected_action")
                        if not selected_action:
                            st.warning("Select an action first.")
                        else:
                            log_event(team_id=t.id, player_id=p.id, action=selected_action)
                            st.rerun()

# CENTER: Timer and Actions
with center:
    st.markdown("### Timer & Actions")
    
    # Display timer
    minutes, seconds, remaining = get_timer_display()
    timer_display = f"{minutes:02d}:{seconds:02d}"
    st.metric("Time", timer_display, delta=None)
    
    # Timer controls: Go, Pause, Resume
    timer_col1, timer_col2, timer_col3 = st.columns(3)
    
    with timer_col1:
        if st.button("Go", width='stretch', key="go_timer"):
            if not st.session_state.timer_running:
                start_timer()
            st.rerun()
    
    with timer_col2:
        if st.button("Pause", width='stretch', key="pause_timer"):
            if st.session_state.timer_running and not st.session_state.timer_paused:
                pause_timer()
                st.rerun()
    
    with timer_col3:
        if st.button("Resume", width='stretch', key="resume_timer"):
            if st.session_state.timer_paused:
                resume_timer()
                st.rerun()
    
    st.divider()
    
    st.caption("Pick an action, then click a player.")
    action_cols = st.columns(2)
    actions = list(ACTIONS.keys())
    for i, action in enumerate(actions):
        col_idx = i % 2
        if action_cols[col_idx].button(action, width='stretch', key=f"action_{action}"):
            st.session_state["selected_action"] = action

    selected_action = st.session_state.get("selected_action")
    if selected_action:
        st.success(f"Selected: {selected_action}")
    else:
        st.warning("Select an action above.")

# RIGHT: Team B
with right_team:
    if len(teams) > 1:
        t = teams[1]
        st.markdown(f"<div style='border-left: 5px solid {team_b_color}; padding-left: 10px;'><h3>{t.name}</h3></div>", unsafe_allow_html=True)
        score = compute_team_score(t.id, st.session_state.events)
        st.metric("Score", score)

        roster = players_by_team.get(t.id, [])
        if not roster:
            st.info("No players yet.")
        else:
            per_row = 2
            for r in range(0, len(roster), per_row):
                row_players = roster[r : r + per_row]
                btn_cols = st.columns(per_row)
                for j in range(per_row):
                    if j >= len(row_players):
                        btn_cols[j].empty()
                        continue
                    p = row_players[j]
                    label = f"#{p.number} {p.name}" if p.number else p.name
                    if btn_cols[j].button(label, width='stretch', key=f"pbtn_{p.id}"):
                        selected_action = st.session_state.get("selected_action")
                        if not selected_action:
                            st.warning("Select an action first.")
                        else:
                            log_event(team_id=t.id, player_id=p.id, action=selected_action)
                            st.rerun()

# Below: Play-by-play and Live stats
st.divider()
pbp_col, stats_col = st.columns([1.3, 1], gap="medium")

with pbp_col:
    st.subheader("Play-by-play")
    ev_df = events_to_df(st.session_state.events, st.session_state.players, st.session_state.teams)
    if ev_df.empty:
        st.write("No events yet.")
    else:
        # Color rows based on team
        def color_play_by_play(row):
            team_id_to_color = {t.id: st.session_state.team_colors.get(t.id, "#FFFFFF") for t in st.session_state.teams.values()}
            # Get the team_id from the row by looking up the player
            player_name = row.get('player', '')
            team_name = row.get('team', '')
            
            for t in st.session_state.teams.values():
                if t.name == team_name:
                    color = st.session_state.team_colors.get(t.id, "#FFFFFF")
                    # Return light version of team color as background
                    return [f'background-color: {color}20'] * len(row)  # 20 is hex for ~12% opacity
            return [''] * len(row)
        
        styled_df = ev_df.iloc[::-1].style.apply(color_play_by_play, axis=1)
        st.dataframe(styled_df, width='stretch', height=420)

with stats_col:
    st.subheader("Live stats")
    
    # Team A Stats
    if len(teams) > 0:
        st.markdown(f"<div style='border-bottom: 3px solid {team_a_color}; padding-bottom: 5px; margin-bottom: 10px;'><b>{teams[0].name}</b></div>", unsafe_allow_html=True)
        
        stats_df = compute_player_stats(st.session_state.players, st.session_state.events)
        team_name_by_id = {t.id: t.name for t in st.session_state.teams.values()}
        stats_df.insert(1, "Team", stats_df["team_id"].map(team_name_by_id))
        
        # Filter for team A only
        stats_a = stats_df[stats_df["team_id"] == teams[0].id]
        display_cols = ["#", "Player", "PTS", "FGM", "FGA", "FG%", "3PM", "3PA", "3P%", "TOV"]
        available_cols = [c for c in display_cols if c in stats_a.columns]
        
        if stats_a.empty:
            st.write("No players")
        else:
            stats_a_sorted = stats_a.sort_values(["#", "Player"], ascending=[True, True])
            st.dataframe(stats_a_sorted[available_cols], width='stretch', height=200, hide_index=True)
    
    # Team B Stats
    if len(teams) > 1:
        st.markdown(f"<div style='border-bottom: 3px solid {team_b_color}; padding-bottom: 5px; margin-top: 20px; margin-bottom: 10px;'><b>{teams[1].name}</b></div>", unsafe_allow_html=True)
        
        stats_df = compute_player_stats(st.session_state.players, st.session_state.events)
        team_name_by_id = {t.id: t.name for t in st.session_state.teams.values()}
        stats_df.insert(1, "Team", stats_df["team_id"].map(team_name_by_id))
        
        # Filter for team B only
        stats_b = stats_df[stats_df["team_id"] == teams[1].id]
        display_cols = ["#", "Player", "PTS", "FGM", "FGA", "FG%", "3PM", "3PA", "3P%", "TOV"]
        available_cols = [c for c in display_cols if c in stats_b.columns]
        
        if stats_b.empty:
            st.write("No players")
        else:
            stats_b_sorted = stats_b.sort_values(["#", "Player"], ascending=[True, True])
            st.dataframe(stats_b_sorted[available_cols], width='stretch', height=200, hide_index=True)

# Auto-rerun when timer is running to update display
if st.session_state.timer_running and not st.session_state.timer_paused:
    time.sleep(0.5)
    st.rerun()
