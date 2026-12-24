"""Which parts of `ui/app.py` and `agent_tick.py` the last 30 days' merges touched (TD-3442). Run by hand from the
checkout: `python3 docs/decisions/2026-12-23-where-the-two-largest-files-change/where_changes_fall.py`. A merge counts
once for each part it touches; a part is a function, or the group of `PARTS` its name is in."""

from __future__ import annotations

import ast
import collections
import concurrent.futures
import re
import subprocess

APP, TICK = "src/shiftlead/ui/app.py", "src/sessionorc/agent_tick.py"
# The first pattern that matches a function's name names its part: for `app.py` a nested route's own name, for
# `agent_tick.py` a method's. A name none matches stays in the file.
PARTS = {
    APP: [
        (r"^(Readings|counts_of|tab_counts|repo_boards|repo_teams|doer_\w+|road_refusal|_passer_names|refill|"
         r"declared_\w+|wait_for_queue|repos_omit|_rows_loading|CardRefused|agent_call\w*|inbox_reading|mail_reading|"
         r"card_mail|_with_you|director_\w+)$", "readings"),
        (r"^(team_rows|flow_views|group_heads|heads|home_\w+|work_marks|person_view|inbox_html|chip_\w+|press_\w+|"
         r"_press_args|_still_running|_team_http|attach_piece|_drafted|_draft_of|rows_p\w+|pressed|"
         r"_(rec|perm|ids|until|team|clear_mark|alarm|reply|pack|unpack))$", "shared"),
        (r"^(org|focus|transcript|resume_\w+|switch_\w+|attach_file|pane_paths|item_paths|git_files|action|api_inbox|"
         r"_sent_read|api_sessions|paths_for|not_own_shell)$", "sessions pages"),
        (r"^(repo_page|repo_shot|rounds_lines|_rounds_tail)$", "repo page"),
        (r"^(new_\w+|roles_view|_roles_for|repos_on|api_(repos|team_review|team_line|roles|saved\w*|dir_check|worktrees|"
         r"room|occupancy|name_check)|_saved_prompts|witness_press|member_submit|shell|login_options|login_prefill|"
         r"form_\w+|profile_adapter|tool_profile|own_setup_note|remote_repos|silent|HostSilent|away_host|unanswered|"
         r"config_on|files_on|repo_of)$", "new session"),
        (r"^(entry_\w+|api_entry\w*|api_rank_move|api_ledger_start|ledger_start_form|kept_start|hand_team)$",
         "entries"),
        (r"^(queue_\w+|page_chrome|part_page|card_page)$", "queue"),
        (r"^(spend_\w+|shape_\w+)$", "spend"),
        (r"^(tools_\w+|login_tree|price_fills|node_part|node_tools|gauges_once|briefs_\w+|_brief_row|flows_\w+|_on_node|"
         r"_shown_folder|_setting_text)$", "tools, briefs, flows"),
        (r"^(team_\w+|teams_first|builtins_\w+|repo_builtins|api_team\w*|stop_tail|_lead_stopped|_team_mark|"
         r"_first_shape_gone)$", "teams"),
        (r"^(settings_\w+|director_brief|body_of|answer|_or_none)$", "settings"),
        (r"^(inbox_\w+|api_fold|api_person_\w+|poll_body|board_hand|board_root_of|_lift_builds|_relay_text|_row_line|"
         r"_no_line|_form_index|_repo_of_board|json_\w+|gzip_ok|api_settings_person)$", "inbox"),
        (r"^(fan_\w+|card_delta|usage_redraw|events|term|help_page)$", "stream"),
    ],
    TICK: [
        (r"^_(log_(pass|runs|one)|seed_run_log)$", "run logs"),
        (r"^_(memory_\w+|start_walk|walk\w*|left_view)$", "memory"),
        (r"^_?(sweep(_snapshot|_tool_temp|_caches|_worktrees|_branches)?|pressure_\w+|full_pass|low_\w+|disk_\w+|"
         r"rpc_disk\w*|reclaim|prune_\w+|scratch_\w+|seat_(root|free)|copies_root|with_room|hold_\w*locks|tell_seats)$",
         "disk"),
        (r"^_(seat_\w+|fill\w*|prompt_causes|ready_cause|filing_answers|watch_\w+|team_causes|swept_met|asks_cause|"
         r"tagging_seat|sweep_idle|started_teams|repo_teams|builtin\w*|live_teams|first_seat|tag_cause|unfillable_word|"
         r"director_\w+|close_director_note|team_primer|on_set_login|node_\w+|turned_unserved|stop_held|"
         r"permission_pending|is_director)$", "seats"),
        (r"^_(refresh_repos|ledger_mtimes|live_commits|held_keys|read_repos?|fork_lines|merge_bound|read_ledger|"
         r"reread_repo|settle\w*|read_boards)$", "repo reading"),
        (r"^_(refresh_usage\w*|usage_(live|remote_live|theirs|only_due|spread|young|seed|reading|limits)|hook_lift_due)$",
         "usage readings"),
        (r"^_(enforce_\w+|gate_\w+|projection_notes|unknown_for|usage_name|team_stop_\w+)$", "gate and stop times"),
        (r"^_(stuck_\w+|pr_facts|job_order|missed_\w+)$", "stuck work"),
        (r"^_refresh_(model|context|shells|links|prompts)$", "tool readings"),
        (r"^_(tick_pass|due_\w+|list_panes|id_pass|read_sessions)$", "the tick's own list"),
    ],
}  # fmt: skip
SPLIT_IN = re.compile(r"^(_\w+_routes|create_app)$")  # read route by route


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def spans(path: str, src: str) -> list[tuple[int, int, str]]:
    out: list[tuple[int, int, str]] = []

    def part(name: str) -> str:
        return next((p for pat, p in PARTS[path] if re.match(pat, name)), "stays")

    for n in ast.parse(src).body:
        if isinstance(n, ast.Import | ast.ImportFrom):
            out.append((n.lineno, n.end_lineno or n.lineno, "imports"))
        elif isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            if n.name == "TickMixin" or SPLIT_IN.match(n.name):
                kids = [m for m in n.body if isinstance(m, ast.FunctionDef | ast.AsyncFunctionDef)]
                out += [
                    (min([m.lineno, *(d.lineno for d in m.decorator_list)]), m.end_lineno or m.lineno, part(m.name))
                    for m in kids
                ]
            else:
                out.append((n.lineno, n.end_lineno or n.lineno, part(n.name)))
    return out


def touched(job: tuple[str, str]) -> set[str]:
    path, sha = job
    where = spans(path, git("show", f"{sha}:{path}"))
    hit: set[str] = set()
    for m in re.finditer(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", git("show", "-U0", "--format=", sha, "--", path), re.M):
        a = int(m[1])
        b = a + max(int(m[2] or 1), 1) - 1
        hit |= {name for x, y, name in where if x <= b and y >= a}
    return hit


def main() -> None:
    since = ("--since=30 days ago", "origin/main", "--")
    print("merges that touched src:", len(git("log", "--format=%H", *since, "src").split()))
    with concurrent.futures.ProcessPoolExecutor(4) as pool:
        for path in (APP, TICK):
            shas = git("log", "--format=%H", *since, path).split()
            hits = list(pool.map(touched, [(path, s) for s in shas], chunksize=8))
            tip = git("show", f"origin/main:{path}")
            size: collections.Counter[str] = collections.Counter()
            for a, b, name in spans(path, tip):
                size[name] += b - a + 1
            count = collections.Counter(n for h in hits for n in h)
            parts = [h - {"imports"} for h in hits]
            print(f"\n{path}: {tip.count(chr(10))} lines, {len(shas)} merges")
            for name, n in count.most_common():
                print(f"  {name:24} {n:4} merges {size[name]:6} lines")
            print(f"  the imports alone: {sum(not p for p in parts)}; one part: {sum(len(p) == 1 for p in parts)}")


if __name__ == "__main__":
    main()
