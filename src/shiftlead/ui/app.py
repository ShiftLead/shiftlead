"""The shiftlead web UI (design §4.5): server-rendered pages, one `/events` websocket per tab
pushing rendered cards, one `/term/<id>` websocket per open Focus terminal. Phase 1: the local
host only, from `hosts.yml`'s `local` entry; ssh transport arrives in phase 2.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import contextvars
import gzip
import html
import json
import mimetypes
import os
import re
import time
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from functools import cached_property, partial
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any, Literal, overload
from urllib.parse import parse_qsl, quote, urlencode

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from markupsafe import Markup
from starlette.background import BackgroundTask

from sessionorc import (
    adapters,
    board_moved,
    briefs,
    entryid,
    gitinfo,
    hosts,
    logins,
    mail,
    naming,
    notify,
    paths,
    person_words,
    readcount,
    reports,
    roomwait,
    teamstore,
    terminal,
    termwire,
    workorders,
)
from sessionorc import board as board_mod
from sessionorc import client as client_mod
from sessionorc import director_work as director_mod
from sessionorc import ledger as ledger_mod
from sessionorc import ledgerboard as lb
from sessionorc import reading as reading_mod
from sessionorc import settings as settings_mod
from sessionorc import settle as settle_mod
from sessionorc import spend as spend_mod
from sessionorc.agent_common import PATHS_RUN_CHARS, PATHS_RUNS_MAX
from sessionorc.client import AgentError, AgentUnavailable, LocalClient
from sessionorc.containers import container_nodes, no_road_words, terminal_road, unreached_words
from sessionorc.instants import instant
from sessionorc.models import (
    GRANTS,
    PERSON,
    clean_shots_at,
    clean_shots_ref,
    entry_open,
    has_control,
    is_ended,
    permission_entry,
    start_note,
    stop_note,
)
from sessionorc.queue import ITEM_REF, card_entries, lift_ask_target, qid, repo_roots
from sessionorc.queue import refs as _refs_of
from sessionorc.store import kept as doing_kept
from sessionorc.termclient import TermClient
from shiftlead import cardtext, feedback, flow3, layers, repoconfig, saved_prompts, teamrun, teams
from shiftlead import org as orgmod
from shiftlead import prefs as prefs_mod
from shiftlead import profiles as profiles_mod
from shiftlead import review as reviewmod
from shiftlead import unattended as unattended_mod
from shiftlead.cli import stop_time as clistop

from . import (
    cardfind,
    cardkeep,
    cardpage,
    entries_review,
    inbox_boxes,
    listnews,
    phone,
    repo_board,
    repo_boxes,
    timing,
    uiconf,
)
from . import cards as cards_mod
from . import find as find_mod
from . import help as helpmod
from . import inbox as inbox_mod
from . import needs as needs_mod
from . import notes as notes_mod
from . import ops as opsmod
from . import render as rendermod
from . import rows as rows_mod
from . import settings_page as setmod
from .cards import (  # re-exported: routes, templates and tests read these from the app (TD-196)
    BRANCH_SHOWN,  # noqa: F401
    COUNT_ORDER,  # noqa: F401
    DEAD,  # noqa: F401
    DEFS_TTL,  # noqa: F401
    FLOW_ACTS,  # noqa: F401
    FLOW_RENAMES,  # noqa: F401
    FLOW_STAGES,  # noqa: F401
    FLOW_WHATS,  # noqa: F401
    FLOWS,  # noqa: F401
    HOLD_WORDS,  # noqa: F401
    LOG_STAYS,  # noqa: F401
    MEMBER_HOLD,  # noqa: F401
    MODE_KEYS,  # noqa: F401
    MODE_VIA_WORDS,  # noqa: F401
    NO_TEAM,  # noqa: F401
    SHELL_CMD_CUT,  # noqa: F401
    STARTING_FOR,  # noqa: F401
    STATE_CLASS,  # noqa: F401
    STATE_ICON_CLASSES,  # noqa: F401
    _clock,  # noqa: F401
    _closing_fields,  # noqa: F401
    _count,  # noqa: F401
    _declared,  # noqa: F401
    _editor_fields,  # noqa: F401
    _first_line,  # noqa: F401
    _held_words,  # noqa: F401
    _host_fields,  # noqa: F401
    _line_fields,  # noqa: F401
    _membership_fields,  # noqa: F401
    _middle,  # noqa: F401
    _mode_fields,  # noqa: F401
    _model_fields,  # noqa: F401
    _own_work_fields,  # noqa: F401
    _presence_fields,  # noqa: F401
    _prompt_fields,  # noqa: F401
    _report_fields,  # noqa: F401
    _restart_fields,  # noqa: F401
    _role_fields,  # noqa: F401
    _said_fields,  # noqa: F401
    _slot_busy,  # noqa: F401
    _slot_caption,  # noqa: F401
    _slot_ceiling,  # noqa: F401
    _slot_declared,  # noqa: F401
    _slot_ended,  # noqa: F401
    _slot_seat,  # noqa: F401
    _slot_stopped,  # noqa: F401
    _slot_tail,  # noqa: F401
    _waiting_fields,  # noqa: F401
    _where_fields,  # noqa: F401
    adapter_missing,  # noqa: F401
    alarm_note,  # noqa: F401
    alarm_to_view,  # noqa: F401
    alarm_view,  # noqa: F401
    answerable,  # noqa: F401
    brief_unsent,  # noqa: F401
    card_order,  # noqa: F401
    card_slot,  # noqa: F401
    closed_keep,  # noqa: F401
    fill_words,  # noqa: F401
    flow_mark,  # noqa: F401
    fold_label,  # noqa: F401
    gated_view,  # noqa: F401
    git_head,  # noqa: F401
    group_place,  # noqa: F401
    held_words,  # noqa: F401
    host_volatile,  # noqa: F401
    keep_line,  # noqa: F401
    keep_words,  # noqa: F401
    live_ended,  # noqa: F401
    mode_line,  # noqa: F401
    mode_part,
    next_act,  # noqa: F401
    pill_title,  # noqa: F401
    pr_repo,  # noqa: F401
    prompt_line,  # noqa: F401
    prs_waiting,  # noqa: F401
    ready_to_close,  # noqa: F401
    record_editor,
    repo_pr_marks,
    restarted_view,  # noqa: F401
    review_wait,  # noqa: F401
    seat_occupant,  # noqa: F401
    shell_cmd,  # noqa: F401
    shells_of,  # noqa: F401
    starting,  # noqa: F401
    state_counts,  # noqa: F401
    state_icons,  # noqa: F401
    stop_held_line,  # noqa: F401
    stop_held_title,  # noqa: F401
    subagent_held,  # noqa: F401
    suspended_note,  # noqa: F401
    swept_words,  # noqa: F401
    terminal_only,  # noqa: F401
    told_parts,  # noqa: F401
    unseen_count,  # noqa: F401
    view,  # noqa: F401
    waiting_view,  # noqa: F401
    waits_of,
)
from .common import (  # re-exported: routes, templates and tests read these from the app (TD-196)
    _CLOCK_ATTR,  # noqa: F401
    _CLOCK_ATTRS,  # noqa: F401
    _CLOCK_TAG,  # noqa: F401
    _DATED_STATE,  # noqa: F401
    _DICT_NAMES,  # noqa: F401
    _DOING_AT,  # noqa: F401
    _MONTHS,  # noqa: F401
    _PROCESS_WORD,  # noqa: F401
    CLOCK_WORDS,  # noqa: F401
    GO_SHOWN,  # noqa: F401
    GRANT_NOTES,  # noqa: F401
    HERE,  # noqa: F401
    ICON_TTL,  # noqa: F401
    METERED_KINDS,  # noqa: F401
    NEAR_CAP,  # noqa: F401
    NO_CONTROLLERS,  # noqa: F401
    NO_GRANTS,  # noqa: F401
    NO_NUMBER,  # noqa: F401
    PLACE_TTL,  # noqa: F401
    PLACE_WAIT,  # noqa: F401
    TOPBAR_TITLES,  # noqa: F401
    UNDESCRIBED_GRANT,  # noqa: F401
    USAGE_AGED,  # noqa: F401
    USAGE_FRESH,  # noqa: F401
    USAGE_SOURCE,  # noqa: F401
    USAGE_UNKNOWN,  # noqa: F401
    USAGE_WHY,  # noqa: F401
    WRAPUP_PROMPT,  # noqa: F401
    _age,  # noqa: F401
    _amount_says,  # noqa: F401
    _and,  # noqa: F401
    _as_session_id,  # noqa: F401
    _clocked,  # noqa: F401
    _countdown,  # noqa: F401
    _down_since,  # noqa: F401
    _from_asker_html,  # noqa: F401
    _getattr,  # noqa: F401
    _icon_cache,  # noqa: F401
    _jinja_getattr,  # noqa: F401
    _left,  # noqa: F401
    _look_for,  # noqa: F401
    _metered_chip,  # noqa: F401
    _money,  # noqa: F401
    _pace_says,  # noqa: F401
    _place_asking,  # noqa: F401
    _place_cache,  # noqa: F401
    _projected,  # noqa: F401
    _recommends_html,  # noqa: F401
    _repo_of,  # noqa: F401
    _reserve_why,  # noqa: F401
    _short_age,  # noqa: F401
    _str_list,  # noqa: F401
    _Templates,  # noqa: F401
    _usage_hover,  # noqa: F401
    _usage_line,  # noqa: F401
    _usage_profiles,  # noqa: F401
    _who_ctx,
    age_now,  # noqa: F401
    aged,  # noqa: F401
    answer_said,  # noqa: F401
    asked_at,
    asked_now,
    asked_once_words,  # noqa: F401
    attach_command,
    bare_id,  # noqa: F401
    build_chip,  # noqa: F401
    cap_first,  # noqa: F401
    card_path,  # noqa: F401
    card_shape,  # noqa: F401
    card_whole,  # noqa: F401
    checkout_of,  # noqa: F401
    clauses,  # noqa: F401
    close_state,  # noqa: F401
    closed_words,  # noqa: F401
    disk_title,  # noqa: F401
    drawn_leads,  # noqa: F401
    editor_file,  # noqa: F401
    editor_file_link,  # noqa: F401
    editor_link,  # noqa: F401
    ends_in,  # noqa: F401
    folded,  # noqa: F401
    form_person,
    go_now,  # noqa: F401
    help_attr,  # noqa: F401
    host_down_rows,
    host_name,  # noqa: F401
    identity_note,  # noqa: F401
    ledger_link,
    lifts_hold,  # noqa: F401
    live_divider,  # noqa: F401
    live_unknown,  # noqa: F401
    log,  # noqa: F401
    md,  # noqa: F401
    node_banner,  # noqa: F401
    node_org_note,  # noqa: F401
    not_answered,  # noqa: F401
    op_by,  # noqa: F401
    org_here,  # noqa: F401
    own_repo,
    page_origin,  # noqa: F401
    part_etag,
    passed_question,  # noqa: F401
    passed_repo,  # noqa: F401
    paths_ctx,  # noqa: F401
    promote_reading,  # noqa: F401
    read_answer,  # noqa: F401
    repo_menu,  # noqa: F401
    repos_of,  # noqa: F401
    restart_note,  # noqa: F401
    role_icons,  # noqa: F401
    role_review,
    routed_around,  # noqa: F401
    rpc,  # noqa: F401
    run_log_name,
    said_text,  # noqa: F401
    shaped,  # noqa: F401
    short_date,  # noqa: F401
    shown_id,  # noqa: F401
    stalled_title,  # noqa: F401
    start_fields,  # noqa: F401
    state_words,  # noqa: F401
    static_url,  # noqa: F401
    stood,  # noqa: F401
    stop_fields,  # noqa: F401
    suggested_answers,  # noqa: F401
    suggested_heads,  # noqa: F401
    team_brief_ids,
    team_reader,  # noqa: F401
    teams_for_form,  # noqa: F401
    teams_view,  # noqa: F401
    templates,  # noqa: F401
    text_repos,
    under_cwd_root,
    usage_accounts,  # noqa: F401
    usage_age,  # noqa: F401
    usage_chip,  # noqa: F401
    usage_clock,
    usage_read,  # noqa: F401
    vscode_url,  # noqa: F401
    who_note,
    with_lines,  # noqa: F401
)
from .counts import CountsKeeper
from .fanout import FAILED, SAID_MAX, Every, Fanout, OpenRate, Stream, refresh, tell_runs
from .inbox import (  # re-exported: routes, templates and tests read these from the app (TD-196)
    _CONTEXT_BULLET,  # noqa: F401
    _FIND_EDGE,  # noqa: F401
    _FIXED_REASONS,  # noqa: F401
    _IN_FULL_BULLET,  # noqa: F401
    _NO_LIMITED,  # noqa: F401
    _NO_STALLED,  # noqa: F401
    _REPO_REF,  # noqa: F401
    _TAG,  # noqa: F401
    BOARD_ACTS,  # noqa: F401
    BOARD_WAIT_DAYS,  # noqa: F401
    CI_BILLING_REASON,  # noqa: F401
    GH_USER_TTL,  # noqa: F401
    GH_USER_WAIT,  # noqa: F401
    HAND_TITLE,  # noqa: F401
    HANDED_READ,  # noqa: F401
    INBOX_SECTIONS,  # noqa: F401
    LEDGER_FRESH,  # noqa: F401
    LOOK_KINDS,  # noqa: F401
    MAIL_LIKE,  # noqa: F401
    NEEDS_YOU_ROWS,  # noqa: F401
    NOT_YET_ANSWERS,  # noqa: F401
    ORG_BILLING,  # noqa: F401
    OWING_CLOSES,  # noqa: F401
    OWING_KINDS,  # noqa: F401
    PERSON_ASK_KINDS,  # noqa: F401
    PULLS,  # noqa: F401
    RAIL_KIND_NAMES,  # noqa: F401
    RAIL_KINDS,  # noqa: F401
    RAIL_NO_TEAM,  # noqa: F401
    RAIL_SECTION_NAMES,  # noqa: F401
    RAIL_SECTIONS,  # noqa: F401
    RAIL_UNDER,  # noqa: F401
    RESTART_SUBJECTS,  # noqa: F401
    SHOT_DIR,  # noqa: F401
    SHOT_NAME,  # noqa: F401
    SHOT_TTL,  # noqa: F401
    SHOT_WAIT,  # noqa: F401
    SHOTS_MAX,  # noqa: F401
    STATE_SUBJECTS,  # noqa: F401
    USER_BILLING,  # noqa: F401
    WORKS,  # noqa: F401
    _added_words,  # noqa: F401
    _ahead_words,  # noqa: F401
    _answered_of,  # noqa: F401
    _blocked_words,  # noqa: F401
    _board_age,  # noqa: F401
    _board_choices,  # noqa: F401
    _board_holder,  # noqa: F401
    _board_named,  # noqa: F401
    _board_order,  # noqa: F401
    _board_repo,  # noqa: F401
    _board_split,  # noqa: F401
    _civil,  # noqa: F401
    _decided,  # noqa: F401
    _director_says,  # noqa: F401
    _early_names,  # noqa: F401
    _find_text,  # noqa: F401
    _gh_user_type,  # noqa: F401
    _gh_user_type_read,  # noqa: F401
    _git_files,  # noqa: F401
    _held_answered,  # noqa: F401
    _hold_inputs,  # noqa: F401
    _holder_rank,  # noqa: F401
    _holder_where,  # noqa: F401
    _indent,  # noqa: F401
    _item_prefix,  # noqa: F401
    _ledger_beside,  # noqa: F401
    _ledger_cross,  # noqa: F401
    _ledger_group,  # noqa: F401
    _ledger_stamp,  # noqa: F401
    _live_named,  # noqa: F401
    _login_named,  # noqa: F401
    _moved_checkout,  # noqa: F401
    _moved_fields,  # noqa: F401
    _needs_key,  # noqa: F401
    _next_due,  # noqa: F401
    _order_teams,  # noqa: F401
    _orphan_held,  # noqa: F401
    _outcome_of,  # noqa: F401
    _owing,  # noqa: F401
    _parts_of,  # noqa: F401
    _parts_text,  # noqa: F401
    _parts_words,  # noqa: F401
    _pr_named,  # noqa: F401
    _pr_parts,  # noqa: F401
    _rail_teams,  # noqa: F401
    _reason_named,  # noqa: F401
    _record_name,  # noqa: F401
    _resolved,  # noqa: F401
    _row_find,  # noqa: F401
    _s,  # noqa: F401
    _said_at,  # noqa: F401
    _same_ref,  # noqa: F401
    _shot_host_down,  # noqa: F401
    _shot_on_host,  # noqa: F401
    _shot_on_origin,  # noqa: F401
    _shot_seen,  # noqa: F401
    _stuck_cut,  # noqa: F401
    _stuck_head,  # noqa: F401
    _stuck_job_words,  # noqa: F401
    _stuck_named,  # noqa: F401
    _stuck_queued,  # noqa: F401
    _stuck_reason,  # noqa: F401
    _stuck_said,  # noqa: F401
    _subject_of,  # noqa: F401
    _trail_rows,  # noqa: F401
    _uncounted,  # noqa: F401
    _waiting_names,  # noqa: F401
    _with_subject,  # noqa: F401
    _words_of,  # noqa: F401
    billing_url,  # noqa: F401
    board_answered,  # noqa: F401
    board_body,  # noqa: F401
    board_card,  # noqa: F401
    board_choices,  # noqa: F401
    board_consequences,  # noqa: F401
    board_detail,  # noqa: F401
    board_due_now,  # noqa: F401
    board_hand_of,  # noqa: F401
    board_head,  # noqa: F401
    board_horizon,  # noqa: F401
    board_in_full,  # noqa: F401
    board_item_file,  # noqa: F401
    board_line,  # noqa: F401
    board_reading,
    board_rows,  # noqa: F401
    board_standing,  # noqa: F401
    board_standings,  # noqa: F401
    board_subject_text,  # noqa: F401
    board_text,  # noqa: F401
    board_waiting_on,  # noqa: F401
    board_waits,  # noqa: F401
    board_work_words,  # noqa: F401
    ci_not_run_kinds,
    ci_not_run_rows,
    delegated_for,  # noqa: F401
    disk_low_rows,
    drawn_text,  # noqa: F401
    drop_held,
    find_matches,  # noqa: F401
    find_words,  # noqa: F401
    fork_pr_rows,
    handed_rows,  # noqa: F401
    held_mail_mark,  # noqa: F401
    held_row,
    horizon_left,
    horizon_of,  # noqa: F401
    idle_open_mark,  # noqa: F401
    idle_open_said,  # noqa: F401
    in_place,  # noqa: F401
    inbox_sections,  # noqa: F401
    kept_copy,  # noqa: F401
    killed_held,  # noqa: F401
    killed_rows,
    killed_title,  # noqa: F401
    kind_subject,  # noqa: F401
    ledger_for_you,  # noqa: F401
    ledger_rows,  # noqa: F401
    left_behind_rows,
    lifts_homed,  # noqa: F401
    live_look,  # noqa: F401
    login_pr_rows,
    login_pr_said,  # noqa: F401
    login_pr_state,  # noqa: F401
    look_pair,  # noqa: F401
    look_review,  # noqa: F401
    look_seat,
    look_shots,  # noqa: F401
    memory_low_rows,
    needs_person,  # noqa: F401
    not_clear_on,  # noqa: F401
    notice_rows,
    origin_case,  # noqa: F401
    origin_firsts,  # noqa: F401
    origin_note,  # noqa: F401
    prefs_rows,
    promote_rows,  # noqa: F401
    pull_tail,  # noqa: F401
    rail_counts,  # noqa: F401
    rail_kind,  # noqa: F401
    rail_picks,  # noqa: F401
    rail_rows,  # noqa: F401
    red_pr_rows,
    refs_attr,  # noqa: F401
    restart_mark,  # noqa: F401
    restart_subject,  # noqa: F401
    review_pr,  # noqa: F401
    room_wait_rows,
    row_find,  # noqa: F401
    row_places,  # noqa: F401
    row_pr_refs,  # noqa: F401
    row_refs,  # noqa: F401
    row_repo,  # noqa: F401
    row_searched,  # noqa: F401
    row_subject,  # noqa: F401
    row_words,  # noqa: F401
    section_counts,  # noqa: F401
    sections_held,
    shot_bytes,  # noqa: F401
    shot_read_from,
    shot_root,  # noqa: F401
    state_kind,  # noqa: F401
    state_rows,  # noqa: F401
    stuck_cut,  # noqa: F401
    stuck_onto_boards,  # noqa: F401
    stuck_onto_handed,  # noqa: F401
    stuck_onto_holders,  # noqa: F401
    stuck_rows,
    subject_is_lead,  # noqa: F401
    text_refs,  # noqa: F401
    with_standings,
)
from .org import (  # re-exported: routes, templates and tests read these from the app (TD-196)
    COMPLETED_HOVER,  # noqa: F401
    COMPLETED_ROWS,  # noqa: F401
    COMPLETED_WORD,  # noqa: F401
    DOER_WIDTH,  # noqa: F401
    DOING_PER_MEMBER,  # noqa: F401
    DOING_SHOWN,  # noqa: F401
    FACETS,  # noqa: F401
    GREY_YOU,  # noqa: F401
    HEADS_DELTA_EVERY,  # noqa: F401
    HEADS_EVERY,  # noqa: F401
    HEADS_IDLE_EVERY,  # noqa: F401
    HOLDERS_WIDTH,  # noqa: F401
    LEDGER_VIEWS,  # noqa: F401
    LIGHT_KEYS,
    MOTION_PRIORITIES,  # noqa: F401
    NO_ROLE,  # noqa: F401
    PRIORITY_BARS,  # noqa: F401
    REF_WIDTH,  # noqa: F401
    ROLLUP_CLS,  # noqa: F401
    ROLLUP_ROWS,  # noqa: F401
    ROLLUP_STATES,  # noqa: F401
    SHAPE_KEYS,
    UNDER_WAY_SHOWN,  # noqa: F401
    WINDOWS,  # noqa: F401
    _bars,  # noqa: F401
    _blocks,  # noqa: F401
    _chip_of_role,  # noqa: F401
    _holders_width,  # noqa: F401
    _https,  # noqa: F401
    _KindBars,  # noqa: F401
    _ledger_parts,  # noqa: F401
    _own_stop,  # noqa: F401
    _pr_states,  # noqa: F401
    _reading_of,  # noqa: F401
    _rollup_block,  # noqa: F401
    _rollup_debt,  # noqa: F401
    _stage_named,  # noqa: F401
    _stamped,  # noqa: F401
    answer_blocks,  # noqa: F401
    answer_members,  # noqa: F401
    ask_blocks,  # noqa: F401
    asked_line,  # noqa: F401
    compact_line,  # noqa: F401
    completed_faces,  # noqa: F401
    completed_in,  # noqa: F401
    completed_title,  # noqa: F401
    doing_entries,  # noqa: F401
    doing_rows,  # noqa: F401
    doing_shown,  # noqa: F401
    drawn_facets,  # noqa: F401
    entries_by_id,
    held_titles,  # noqa: F401
    lane_count,  # noqa: F401
    lanes_line,
    motion_phases,  # noqa: F401
    motion_rows,  # noqa: F401
    no_lane_ids,  # noqa: F401
    no_lane_title,  # noqa: F401
    open_asks,
    pr_ref,  # noqa: F401
    repo_facet,  # noqa: F401
    repo_named,  # noqa: F401
    rollup,  # noqa: F401
    rollup_counted,  # noqa: F401
    rollup_rows,  # noqa: F401
    stage_kind,  # noqa: F401
    team_lanes,  # noqa: F401
    team_named,  # noqa: F401
    team_repo,  # noqa: F401
    team_summary,  # noqa: F401
    under_way_title,  # noqa: F401
)
from .partsput import Card, Making, load_sums
from .queue import (
    GROUP_WORD,
    WANTS,
    WINDOW_LABEL,
    WINDOW_WORD,
    CardPageElsewhere,
    Fleet,
    ReadingStep,
    Sessions,
    apply_picks,
    as_sessions,
    asked_once,
    attach,
    beside_td,
    blocked_unreplied,
    bound_queue,
    card_index,
    card_page_find,
    card_page_ids,
    card_session,
    card_view,
    card_wants,
    claim_on,
    covered,
    design_link,
    draw_card,
    draw_wants,
    filter_chips,
    is_beside,
    item_start,
    items_n,
    line_early,
    line_holds,
    picks_query,
    queue_picks,
    queue_view,
    queue_window,
    reading_step,
    row_cards,
    same_td,
    send_window,
    split_later,
    waits_on_me,
    walk_mine,
    want_of,
)
from .queue import row_key as queue_row_key
from .repo import (  # re-exported: routes, templates and tests read these from the app (TD-196)
    COMPLETED_FOLD,  # noqa: F401
    ENTRY_PREFIX,
    ENTRY_SLUG_WHY,
    ENTRY_TRIES,
    FLAGGED,  # noqa: F401
    FORK_TITLE,  # noqa: F401
    LEDGER_FOLD,  # noqa: F401
    LEDGER_LISTS,  # noqa: F401
    LOCAL_ID,  # noqa: F401
    PRIORITY_RANK,  # noqa: F401
    _parts,  # noqa: F401
    _seen_words,  # noqa: F401
    _tid,  # noqa: F401
    compact_in,  # noqa: F401
    completed_rows,
    debt_cards,  # noqa: F401
    design_builds,  # noqa: F401
    doing_aged,
    doing_chips,
    doing_sent,
    entry_branch_exists,
    entry_line,
    entry_role,
    entry_servicing,  # noqa: F401
    entry_teams,
    flow_head,  # noqa: F401
    fork_title,  # noqa: F401
    homes_band,
    ledger_kept,  # noqa: F401
    ledger_lists,  # noqa: F401
    ledger_pass,
    line_title,  # noqa: F401
    lists_reading,
    login_tag,  # noqa: F401
    missing_seams,
    org_layout,
    pr_rows,  # noqa: F401
    pr_standing,  # noqa: F401
    repo_doing,
    repo_items,
    repo_line,  # noqa: F401
    repo_window,
    seat_names,  # noqa: F401
    send_folds,
    size_line,
    stale_defs,
    strip_group,  # noqa: F401
    team_groups,
    team_notes,
    waiting_sent,
    who_for_what,  # noqa: F401
    with_listed,
)
from .rows import RowsKeeper
from .spend import INTERACTIVE as SPEND_INTERACTIVE
from .spend import OUTSIDE as SPEND_OUTSIDE
from .spend import SPEND_TTL, shape_view, spend_picks, spend_view, titles_of
from .ticket import gather_steps  # also registers the ticket card's template globals
from .transcript import (
    TRANSCRIPT_TURNS,
    ended_run_head,
    ended_run_here,
    transcript_editor,
    transcript_paths,
    transcript_view,
)

# -- the Inbox's board reading, kept here: the suite patches both names on the app (TD-196) --------


def remember_ok(e: Mapping[str, Any]) -> bool:
    """Whether the person's reply to this entry may carry **Remember this** (§4.9b *Remember this*, §4.5a *Inbox row:
    passed up*, TD-663): a question whose `passes` name the director — a pass to a seat, which only the director takes
    — or an *answered for you* row the director answered (its `answered.level`); the home checks it again."""
    if e.get("orphaned"):
        return False  # its answer goes to the board and the holders, never the director: the home refuses the tick
    passes = e.get("passes") if isinstance(e.get("passes"), list) else []
    if any(isinstance(p, Mapping) and str(p.get("to") or "person") != "person" for p in passes):
        return True
    answered = e.get("answered") if isinstance(e.get("answered"), Mapping) else {}
    return bool(answered.get("level"))


def _passer_names(e: Mapping[str, Any], names: Mapping[Any, Any]) -> dict[str, str]:
    """Each passer of a question passed up, by the name it is known by (§4.5a *Inbox row: passed up*, TD-661)."""
    passes = e.get("passes") if isinstance(e.get("passes"), list) else []
    bys = {str(p.get("by")) for p in passes if isinstance(p, dict) and p.get("by")}
    return {by: str(names.get(by, by)) for by in bys}


def repo_teams(org: orgmod.Org, host: str, switched: Mapping[str, str] | None = None) -> dict[str, str]:
    """Each checkout on `host` → the first team whose `repo:` is it, in definition order (design §4.9
    *Teams*): a repo has any number of teams, and where one must be named — Add entry's hand-to
    default — it is the first. A board row names its repo instead
    (`repo_boards`, TD-741). `switched` (`uiconf.switched_teams()`, team → repo), for the pages' display readings
    alone (the Queue's team per repo, the Repo page's teams; §4.9d *A switched team is its setting*, TD-2584):
    a switched team's repo is its setting's, and a team only `settings.yml` holds names a checkout no definition
    names, after the definitions' teams."""
    out: dict[str, str] = {}
    said = dict(switched or {})
    pairs = [(n, said.get(n) or t.repo) for n, t in org.teams.items()]
    pairs += [(n, r) for n, r in said.items() if n not in org.teams]
    for tname, repo in pairs:
        if path := org.checkout(repo, host):
            out.setdefault(str(Path(path).expanduser().resolve()), tname)
    return out


def road_refusal(org: orgmod.Org, root: str, road: str, host: str) -> str:
    """Why **Done…** or **Back to design…** on a ledger row of the checkout `root` is refused before the home
    is asked (design §4.5 screen 12 *any open row*, TD-905), or '': no team's `repo:` is the checkout, so
    nobody would read the decided line; and, for Back to design, no member's lane and no stage of a
    servicing team's current flow takes `design-first`, so nobody would design it. The road `session` is
    **Have a session do it** on an `act` line of that checkout's board (§4.5 screen 12 *Three verbs: Have a
    session do it*, TD-1624): the same read with `free-pick`, so nobody would take the work — one function for
    the button's draw and its stale press's 409, so they never disagree. A team that has never run reads as
    any other. The RPC, `sessionorc`'s own code, reads no `org.yml`, so the page says it. After the cut-over no
    team or lane is read, so no road is refused for lack of one: a decided line is a job's, and rule 13 reports one
    nobody holds (§4.9e)."""
    if teamstore.first_shape_off():
        return ""
    want = Path(root).expanduser().resolve()
    serving = [
        t for t in org.teams.values() if (p := org.checkout(t.repo, host)) and Path(p).expanduser().resolve() == want
    ]
    if not serving:
        # a moved repo's **Done…** writes the entry itself: no session reads a line (§4.4b). A checkout that cannot
        # be read is not known to have moved, so its press is refused as an old one's
        with contextlib.suppress(board_mod.Refused):
            if road == "done" and board_moved.moved_tree(root):
                return ""
        return f"no team services {want.name}: nobody would read the line"
    if road not in ("design", "session"):
        return ""
    lane = "design-first" if road == "design" else "free-pick"
    for t in serving:
        if any(lane in m.lane for m in t.members):
            return ""
        under = teams.compiled(org, t, t.host or host, host, None)
        if under is not None and any(lane in st.lane for st in under.flow.stages):
            return ""
    if road == "session":
        return f"no lane of {serving[0].repo} takes a work order: nobody would take the work"
    names = ", ".join(t.name for t in serving)
    return f"no lane of {names} takes design-first: nobody would design it"


def doer_target(  # noqa: C901 — TD-3732
    org: orgmod.Org,
    board_root: str,
    doer: str,
    host: str,
    declared: Mapping[str, Collection[str]] | None = None,
    records: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any] | None:
    """Where an `act` line's `Doer:` hands its step (§4.5 screen 12 *Three verbs: Have a session do it*, TD-1660),
    read synchronously from `org.yml` — one function for the press and the draw. None where it does not resolve:
    a value that does not read, a repo with no registered root, no team servicing it, a named team that does not
    service its `repo:`, or no techlead seat. `{own: True}` where it names the board's own repo (compared by
    resolved root) or a team whose `repo:` it is: TD-1624's press. Else `{root, repo, team, teams}`, `teams` the
    servicing teams (`entry_teams`, the ledger's declared order) with the named team first, `team` it or ''.
    After the cut-over a team and its seat are read from `records`' built-in tech leads alone (§4.9d, §4.9e)."""
    parsed = lb.doer_value(str(doer or ""))
    if parsed is None:
        return None
    kind, name = parsed
    records = list(records)
    off = teamstore.first_shape_off()
    roots = {str(Path(r).expanduser().resolve()): Path(r).name for r in hosts.local_host().repos()}
    team = ""
    if kind == "team" and off:
        seat = next(
            (
                r
                for r in records
                if r.get("builtin") == "techlead"
                and not r.get("superseded_by")
                and r.get("repo")
                and str(r.get("team") or "").casefold() == name.casefold()
            ),
            None,
        )
        if seat is None:
            return None
        team, root = str(seat["team"]), str(Path(str(seat["repo"])).expanduser().resolve())
    elif kind == "team":
        t = next((t for n, t in org.teams.items() if n.casefold() == name.casefold()), None)
        if t is None:
            return None
        team = next(n for n in org.teams if n.casefold() == name.casefold())
        path = org.checkout(t.repo, host)
        root = str(Path(path).expanduser().resolve()) if path is not None else ""
    else:
        path = org.checkout(name, host)
        root = str(Path(path).expanduser().resolve()) if path is not None else ""
        if root not in roots:
            root = next((r for r, n in roots.items() if n == name), "")
    if not root or root not in roots:
        return None
    if root == str(Path(board_root).expanduser().resolve()):
        return {"own": True}
    said = (declared or {}).get(root, ())
    servicing = teams.builtin_servicing(records, root, said) if off else entry_teams(org, root, host, said)
    if team:
        named = next((t for t in servicing if t["team"] == team), None)
        if named is None or not named["seat"]:
            return None
        servicing = [named, *(t for t in servicing if t is not named)]
    elif not servicing or not servicing[0]["seat"]:
        return None
    # a repo doer names no team: the home chooses among its tech leads (§4.9b *A handed entry*)
    return {"root": root, "repo": roots[root], "team": team, "teams": servicing}


def doer_hands(
    org: orgmod.Org,
    host: str,
    declared: Mapping[str, Collection[str]] | None = None,
    records: Iterable[Mapping[str, Any]] = (),
) -> Callable[[str, str], dict[str, Any] | None]:
    """`doer_target` bound to one read of the org, for the board's draw (§4.5 screen 12 *Three verbs: Have a session
    do it*, TD-1660): `(board root, doer) → target`, each pair resolved once per read — the press's own function, so
    the draw and the press agree on whether a doer resolves."""
    seen: dict[tuple[str, str], dict[str, Any] | None] = {}

    def hands(root: str, doer: str) -> dict[str, Any] | None:
        if (root, doer) not in seen:
            seen[(root, doer)] = doer_target(org, root, doer, host, declared, records)
        return seen[(root, doer)]

    return hands


def repo_boards(org: orgmod.Org, host: str, switched: Mapping[str, str] | None = None) -> dict[str, dict[str, Any]]:
    """Each checkout on `host` → what a board row of it carries (§4.5 screen 6 *a board item carries its
    repo*, TD-722, built by TD-741): the board is the repo's, so a row names the repo and no team —
    `name`, the rail's `repo` pick; `label`, *ContractMatch · samscrape* where the repo's project has
    several repos, else the name; and `teams`, every team whose `repo:` it is in definition order, which
    a team pick narrows board rows by and whose rail counts take them in; and `session_do`, whether a lane would take
    an `act` line's work (`road_refusal`'s `session` road, TD-1624), which `board_rows` folds into each row's
    **Have a session do it**. `switched` (`uiconf.switched_teams()`) puts each switched team in its setting's repo's
    `teams`, a file defining it or not, as `repo_teams` reads it (§4.9d, TD-2584)."""
    out: dict[str, dict[str, Any]] = {}

    def entry(repo: str, path: Path) -> dict[str, Any]:
        p = org.heading(repo)
        label = f"{p.title or p.name} · {repo}" if p is not None and len(p.repos) > 1 else repo
        return out.setdefault(str(Path(path).expanduser().resolve()), {"name": repo, "label": label, "teams": []})

    for repo, per_host in org.checkouts.items():
        if path := per_host.get(host):
            entry(repo, path)
    said = dict(switched or {})
    pairs = [(n, said.get(n) or t.repo) for n, t in org.teams.items()]
    pairs += [(n, r) for n, r in said.items() if n not in org.teams]
    for tname, repo in pairs:
        if path := org.checkout(repo, host):
            entry(repo, path)["teams"].append(tname)
    for root, e in out.items():
        e["session_do"] = not road_refusal(org, root, "session", host)
    return out


# -- app -------------------------------------------------------------------------------------------


# design §4.5a Sessions top bar **Inbox** (TD-611): what `/api/person/inbox?counts=1` answers — the top
# bar's numbers, the team headers' *answered for you* marks and the build chip, and nothing rendered
INBOX_COUNTS = (
    "needs",
    "fyi_n",
    "archived_week",
    "overdue_n",
    "snoozed_n",
    "queue_n",
    "alerts_n",
    "also_n",
    "answered_marks",
    "build_chip",
    "agent_down",
)
# The counts with the host agent down: not zero — nothing is *known* to be waiting, which is not
# *nothing is* — and the team headers and the rollup keep what they showed (TD-069, TD-178).
COUNTS_DOWN: dict[str, Any] = {k: None for k in INBOX_COUNTS} | {"snoozed_n": 0, "agent_down": True}


def gzip_ok(request: Request) -> bool:
    """The browser takes a gzipped body: `gzip` among its encodings, not `gzip;q=0`, which says no."""
    return any(
        t.split(";")[0].strip() == "gzip"
        and t.replace(" ", "").partition(";q=")[2] not in ("0", "0.0", "0.00", "0.000")
        for t in request.headers.get("accept-encoding", "").split(",")
    )


def json_body(obj: Any, gz: bool) -> bytes:
    """`obj` as FastAPI encodes a returned dict, gzipped when `gz` — called on a worker thread for a
    body the size of the inbox (TD-611 slice 2), since the loop is the Focus terminal's too."""
    body = json.dumps(jsonable_encoder(obj), ensure_ascii=False, separators=(",", ":")).encode()
    return gzip.compress(body, compresslevel=5) if gz else body


def json_answer(body: bytes, gz: bool) -> Response:
    headers = {"Content-Encoding": "gzip", "Vary": "Accept-Encoding"} if gz else {"Vary": "Accept-Encoding"}
    return Response(body, media_type="application/json", headers=headers)


def tab_counts(sections: Mapping[str, Any]) -> dict[str, int]:
    """The top bar's numbers at first paint (§4.5d *The tab's two numbers*, TD-3902): the Queue tab's alerts and
    everything else that needs the person (its cards' and the counted rows of *Also for you*), which add up to `count`,
    what waits on a person (`person_needs`, the rollup's total), and the Inbox tab's FYI number."""
    alerts = sections.get("alerts_n", 0)
    return {
        "person_needs": sections["count"],
        "person_alerts_n": alerts,
        "person_queue_n": sections["count"] - alerts,
        "person_fyi": sections["fyi_n"],
    }


def counts_of(sections: Mapping[str, Any], build: Any) -> dict[str, Any]:
    """`INBOX_COUNTS` from the Inbox's sections (`inbox_sections`): the one place the top bar's
    numbers are taken from, by the full read, the counts read and the counts keeper alike."""
    return {
        "needs": sections["count"],
        # §4.10 *The Inbox is a queue*: FYI's own quiet number, **never added to the first** — the
        # first is *what needs you*. The page opens the section by itself when this is higher than
        # the browser last saw, which is what stops a folded FYI hiding mail nobody counted.
        "fyi_n": sections["fyi_n"],
        # FYI's archive line (§4.5a *Inbox: FYI, the archive line*, TD-2639): the home's count, drawn while above 0
        "archived_week": sections.get("archived_week", 0),
        "overdue_n": sections["overdue_n"],  # the Org rollup's *m overdue* (TD-178)
        "snoozed_n": needs_mod.inbox_snoozed(sections),
        # the counted rows the Queue draws on their cards (§4.5 screen 6 *Where a row is drawn*, TD-771): the
        # Queue tab's number, and `needs` less it the Inbox tab's (§4.5a *the bar's three groups*, TD-932)
        "queue_n": sections.get("queue_n", 0),
        # …the alerts and *Also for you*'s counted rows (§4.5d *The tab's two numbers*, TD-3902): the three add up
        "alerts_n": sections.get("alerts_n", 0),
        "also_n": sections.get("also_n", 0),
        # §4.5a **team header** → *answered for you* count (§4.9b, TD-075): each row's team and
        # time, and nothing it says — the browser counts those newer than it last opened the group
        # (that memory is the browser's, as FYI's *new* mark is), so the home keeps no read state
        "answered_marks": [{"team": e.get("team") or "", "at": e.get("at") or ""} for e in sections["answered"]],
        # the top bar's **build** chip is drawn again with the counts (§4.5a, TD-539): a merge shows
        # within the readings' cadence without a reload
        "build_chip": build,
        "agent_down": False,
    }


# what `/api/settings/person` takes (§5 `person.terminal`, TD-1947): one key a call
PERSON_TERMINAL_SEND = "person: send {terminal: {copy_on_select: true|false}} or {terminal: {grid: [cols, rows]}}"

# design §4.5a **Focus (exited / closed)** → **Resume** (TD-081 step 2; the plumbing is step 1,
# PR #282). What a one-press resume carries, and what it deliberately does not.
RESUME_CARRIES = ("name", "dir", "adapter", "profile", "repo", "role", "team", "project", "lane", "controllers")
# The first prompt **Reopen and push** writes (§4.5a *Inbox row: state*, TD-081). Fixed text, in
# the source: it is the page's sentence, never anything a session said (§4.2), and what comes of it
# returns as an outcome (§4.10 *Outcomes*). `{nothingowed}` is filled for the record's repo (§4.4b, TD-3623).
REOPEN_AND_PUSH = (
    "Push your branch and open or update its PR, then report the outcome with "
    '`ao msg person --outcome done|blocked|dropped "<one line>" --for <the question this answers>` '
    "— or, if nothing is owed, {nothingowed}."
)


def reopen_prompt(rec: dict[str, Any]) -> str:
    """`REOPEN_AND_PUSH` in the words of the record's repo, both roads where it cannot be read here: another host's
    record, or a checkout that does not read (design §4.4b *What a session is told follows its repo*)."""
    root = rec.get("repo") or rec.get("dir")
    here = str(rec.get("host") or "") in ("", host_name())
    return person_words.fill(REOPEN_AND_PUSH, ledger_mod.checkout_moved(root) if here and root else None)


def resume_create(rec: dict[str, Any], *, prompt: str = "") -> dict[str, Any]:
    """The `create` a one-press **Resume** makes from an exited record (design §4.5a).

    It carries the record's own `name` — which is the whole point: the name check answers
    `supersede`, the new session takes the bare name *and* the record's id, the old record is
    replaced in place and its mail stays with it (§4.10 *a resume under the same name*, built by
    TD-081 step 1). And it carries `dir`, `adapter`, `profile`, `role`, `team`, `project`, `lane`
    and `controllers`, so a live team finds its member where it was.

    **And `repo`, when the record has one** (TD-145). A name identifies one session per *scope*
    (§4.1), and the scope of a session in a worktree is its repo, not the worktree directory: the
    record's id is `ao-<repo>-<name>`. A resume that sent `dir` alone put the worktree's basename
    in the scope — and a worktree named after its session (every team member's is) made
    `ao-<name>-<name>`, collapsed to `ao-<name>`, an id nobody held — so the name check answered
    *free*, a second record appeared beside the one being resumed, and the team showed two of the
    seat (2026-09-24: `ao-techlead-ao-1` beside `ao-agentorc-techlead-ao-1`, and the seat's
    trigger dead with it, since a superseded record is never filled).

    **Never `unattended`.** The session a press starts is *attended*, whatever the record was: an
    unattended session answers its own permission prompts, and a press with no form is no place to
    grant that — least of all to a member whose manager has gone and whose `run_until` has passed.
    Also not carried: `run_until` and `wrapup_prompt` (a deadline that has passed is not one),
    the old `prompt`, and `capabilities` — the grants come from the record's **role**, through the
    same preset path the form takes, so nothing is copied and nothing is dropped."""
    lane = rec.get("lane")
    # *a `create` **on the record's host***: a record of a node's is addressed `id@host` and its
    # `host` is its own, so a resume without it would create the session on the **home** instead —
    # under the name that should have superseded the node's record (review of PR #290). Sent only
    # when it lands elsewhere, which is `Member.create_params`'s convention and §4.4's rule that a
    # client never sends a parameter it has not set.
    host = str(rec.get("host") or "")
    got: dict[str, Any] = {
        "name": str(rec.get("name") or ""),
        "dir": str(rec.get("dir") or ""),
        "adapter": str(rec.get("adapter") or "claude-code"),
        "profile": str(rec.get("profile") or ""),
        "role": str(rec.get("role") or ""),
        "team": str(rec.get("team") or ""),
        "project": str(rec.get("project") or ""),
        "lane": [str(x) for x in lane] if isinstance(lane, list) else [],
        "controllers": [str(c) for c in (rec.get("controllers") or [])],
        "resume": str(rec.get("adapter_id") or ""),
        "unattended": False,
        # the scope the name is checked in (§4.1): sent only when the record has one (§4.4 skew rule)
        **({"repo": str(rec["repo"])} if rec.get("repo") else {}),
        **({"host": host} if host and host != host_name() else {}),
    }
    if rec.get("repo") and rec.get("worktree"):
        # the repo as `dir` with the worktree's name, as the restarts' launch record does: a reaped record's
        # directory is gone and the create refuses one that is, so the start makes the worktree again at the
        # same path, where the tool finds its conversation (§4.1 *Started again*, TD-979)
        got["dir"] = str(rec["repo"])
        got["worktree"] = str(rec["worktree"])
    if prompt:
        got["prompt"] = prompt
    # The **grants** and the **ledger** come from the directory's repo through the record's role,
    # exactly as they do when the form's Role picker is used — not copied off the old record, so a
    # grant a preset has since dropped is dropped here too, and one it has gained is gained. A
    # directory or a role that no longer resolves is not decided here: the create refuses it and
    # the press lands on the form with the agent's own words (`resume_blocked`'s docstring).
    with contextlib.suppress(KeyError, ValueError, OSError):
        cfg = repoconfig.discover(got["dir"] or os.getcwd())
        got["ledger"] = cfg.ledger
        if got["role"]:
            preset = repoconfig.resolve_role(cfg, got["role"])
            got["capabilities"] = [g for g in preset.grants if g in GRANTS]
            # a session started beside a holder had no lane, and keeps none (TD-1984)
            beside = is_beside(got["name"])
            got["lane"] = got["lane"] or ([] if beside else list(preset.lane))
            got["profile"] = got["profile"] or preset.profile or ""
    return got


def resume_blocked(rec: dict[str, Any]) -> str:
    """Why a one-press **Resume** cannot be silent on this record, or "" — *when it cannot be
    silent it is not a guess* (§4.5a): the press lands on the filled-in form with the reason on it.

    Only what is knowable from the record is decided here. Everything else — a directory that is
    gone, a profile or role that no longer exists, a host that is not connected, a name a live
    record has taken since — is the agent's own refusal, which the caller turns into the same
    fall-through in the agent's own words, so no rule of ours can drift from the one that runs."""
    if not is_ended(rec):
        return "this session is still running — there is nothing to resume"
    if not str(rec.get("adapter_id") or ""):
        return "this record holds no tool session id, so there is no conversation to resume"
    if not str(rec.get("name") or "") or not str(rec.get("dir") or ""):
        return "this record has no name or no directory to take back"
    return ""


def switch_blocked(rec: Mapping[str, Any]) -> str:
    """Why **Switch profile…** cannot act on this record, or "" (§4.5a *card: Switch profile…*, TD-2841): it moves a
    `limited` session that holds its tool's conversation id, and nothing else — a record that left `limited` since the
    page drew the button is refused before anything is touched."""
    if str(rec.get("state") or "") != "limited":
        return f"{rec.get('name') or rec.get('id')} is {rec.get('state')}, not limited: there is no cap to move off"
    if not str(rec.get("adapter_id") or ""):
        return "this record holds no tool session id, so there is no conversation to carry to another profile"
    return ""


async def switch_choices(call: Any, rec: Mapping[str, Any]) -> dict[str, Any]:
    """The profiles **Switch profile…** offers a record (§4.5a *card: Switch profile…*, TD-2841): `{choices: [{key,
    label, login}], why}`. After the switch-over, the logins of the record's own tool on the record's host — the New
    session form's Login pick (`login_options`) narrowed to that tool; before it, the `profiles.yml` profiles naming the
    record's adapter. The record's own is left out. A node's record lists its node's logins from the node's last report
    (`tools {host}`, TD-2769, TD-3165), as the + New form does; a node that has not reported says so in
    `tools.unreported`'s words. Before the switch-over a node's record lists none, `profiles.yml` being the home's.
    `why` says why the list is empty."""
    from sessionorc import tools as tools_mod

    adapter = str(rec.get("adapter") or "claude-code")
    host = str(rec.get("host") or "")
    node = host if host and host != host_name() else ""
    choices: list[dict[str, Any]] = []
    if await asyncio.to_thread(teamstore.first_shape_off):
        try:
            read = await (call("tools", host=node) if node else call("tools"))
        except HTTPException as e:
            whose = f"{node}'s" if node else "its"
            return {"choices": [], "why": f"the host agent did not serve {whose} logins: {e.detail}"}
        if node and (unread := tools_mod.unreported(read)):
            return {"choices": [], "why": unread}
        own = {str(rec.get("login") or ""), f"{adapter}:{rec.get('profile') or ''}"}
        for o in login_options(read, {}):
            if o["key"].rpartition(":")[0] == adapter and o["key"] not in own:
                choices.append({"key": o["key"], "label": f"{o['key']} · {o['account']}", "login": True})
    elif node:
        return {"choices": [], "why": f"{node}'s profiles are not read here: switch it from Resume with changes…"}
    else:
        try:
            profs, _default = profiles_mod.load()
        except ValueError as e:
            return {"choices": [], "why": f"profiles.yml could not be read: {e}"}
        for name, prof in profs.items():
            if prof.adapter == adapter and name != str(rec.get("profile") or ""):
                choices.append({"key": name, "label": name, "login": False})
    why = "" if choices else f"no other profile of {adapter} on {node or 'this host'} to move it to"
    return {"choices": choices, "why": why}


def resume_form_url(rec: dict[str, Any], why: str = "") -> str:
    """**Resume with changes…**: New session with every field of `resume_create` filled in, which
    is also where a press that cannot be silent lands, with its reason (§4.5a)."""
    got = resume_create(rec)
    # `capabilities` and `ledger` are the create's, not the form's — §4.5a says capabilities are
    # **not carried**, and the form derives both from the Role picker. `host` is the Host pick's
    # (TD-284 slice 3), carried only when it is another host's record, as the create sends it.
    # no `project` in the form's query: the form reads the badge from the directory (§4.9 *Home and reach*)
    q = {k: v for k, v in got.items() if k in RESUME_CARRIES and k not in ("lane", "controllers", "project") and v}
    if got.get("host"):
        q["host"] = got["host"]
    q["resume"] = got["resume"]
    # A worktree record lands on the form as the form says it: **Where** = new worktree, the
    # worktree's name, and the directory field holding the *repo* — which is what the form's own
    # Start sends (`repo=dir` with `worktree`), so the create checks the name in the record's scope
    # and takes its id back, exactly as the one-press Resume does (TD-145). Keyed on the record's
    # own `worktree` — the field the create sets when it made or reused `<repo>/.claude/worktrees/
    # <name>` — never on `dir != repo`: `ao new --repo` scopes a directory that is a worktree of the
    # repo's without going through that flow, and such a record resumes where it is (review of #543).
    repo = q.pop("repo", "")
    if repo and rec.get("worktree"):
        q["worktree"] = str(rec["worktree"])
        q["where"] = "worktree"
        q["dir"] = repo
    q["lane"] = ", ".join(got["lane"])
    q["controllers"] = ",".join(got["controllers"])
    # *Unattended* as the record had it — on the form, where it is next to its stop time
    q["unattended"] = "on" if rec.get("unattended") else ""
    # **The form is filled in from a record, not opened blank** — which is what lets an *empty*
    # controllers list mean *this record had none* rather than *nothing was said*. Without it the
    # repo's default would be re-ticked and a person who did not notice would Start a session with
    # controllers the record never had (review of PR #290).
    q["prefilled"] = "1"
    if why:
        q["why"] = why
    return "/new?" + urlencode({k: v for k, v in q.items() if v})


def entry_values(repo: str, type_: str, priority: str, ledger: str) -> str:
    """The Add entry session's values block (design §4.3 *The shared text goes in the system prompt, the per-start text
    after it*, TD-1664): what differs between two Add entry starts, typed in the composer ahead of the person's words,
    since its start context (`entry.md` filled with `repoconfig.ADDED_ENTRY`) is the same text for every one."""
    return f"Add entry values — repo: {repo}, Type: {type_}, Priority: {priority}, ledger: {ledger}"


def ledger_start_form(
    root: str, name: str, lane: str, team: str, role: str, manager: str, prompt: str, why: str, nobody: bool = False
) -> str:
    """Where **Start session** lands when it cannot be silent (§4.5a *Inbox row: ledger entry*, TD-678):
    New session filled in as the press would have started it — the repo, a new worktree `td-<n>` under
    that name, the team, the role, the entry as its lane, the team's manager, the opening prompt — with
    the reason on it, as **Resume**'s press lands (`resume_form_url`). Never *Unattended*: the session
    is the person's. Beside another holder (TD-1984) the name is a `with-td-` one and `lane` is empty, so the
    form carries none. `nobody`, **Tell me more**'s (§4.9i, TD-4169), leaves every controller unticked: a session
    with one cannot lift the person's gate (cadence §2.4.7)."""
    q = {
        "dir": root,
        "where": "worktree",
        "worktree": name,
        "name": name,
        "team": team,
        "role": role,
        "lane": lane,
        "controllers": manager,
        "prompt": prompt,
        "prefilled": "1",
        "why": why,
        "press": "start",
        "nobody": "1" if nobody else "",
    }
    return "/new?" + urlencode({k: v for k, v in q.items() if v})


def _form_index(body: Mapping[str, Any]) -> int | None:
    """The index of the form a press filled (`form`, §4.4 *A form's press is the decide*, TD-1698), or None; a
    value that is no index is refused here, its range the agent's."""
    raw = body.get("form")
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise HTTPException(400, "a form is the index of the form pressed")
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise HTTPException(400, "a form is the index of the form pressed") from None


class _WsAttemptLog:
    """Log every websocket upgrade the instant it arrives, before any handler runs. uvicorn logs a
    websocket only once the app accepts or rejects it, so "no line at all" could not distinguish
    "never reached the server" from "hung before accept" (first-use finding 2026-09-06)."""

    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") == "websocket":
            client = scope.get("client") or ("?", "?")
            log.info("websocket attempt from %s:%s for %s", client[0], client[1], scope.get("path"))
        await self.app(scope, receive, send)


GZIP_MIN = 1024  # a body under 1 KB goes as it is (§4.5 *Page loads*, *Compressed*)
PACKED = (b"image/", b"font/", b"application/zip", b"application/gzip")  # compressed already: as it is


class _Gzip:
    """A page, a `part=1` fragment and a static file go gzipped to a browser that takes it (design
    §4.5 *Page loads*, TD-880), with `Vary: Accept-Encoding`. Starlette's own `GZipMiddleware`
    compresses on the loop, which every Focus keystroke shares, so the body is held whole and
    compressed on a worker thread, as `json_body` compresses the counts. Only http: the event
    stream and the terminal are websockets and pass by. A response already encoded (the counts'
    JSON), one compressed by its format (`PACKED`: a font, an image), not a 200, or under `GZIP_MIN`
    is sent as it was."""

    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        gz, ranged = gzip_ok(request), "range" in request.headers
        start: dict[str, Any] | None = None
        chunks: list[bytes] = []
        passing = False

        async def wrapped(message: dict[str, Any]) -> None:
            nonlocal start, passing
            if passing:
                await send(message)
                return
            if message["type"] == "http.response.start":
                headers = {k.lower(): v for k, v in message.get("headers") or ()}
                packed = headers.get(b"content-type", b"").startswith(PACKED)
                if message.get("status") != 200 or b"content-encoding" in headers or ranged or packed:
                    passing = True
                    await send(message)
                else:
                    start = message
                return
            if message["type"] != "http.response.body" or start is None:
                if start is not None:  # a `pathsend` or another body form: the start goes first, as it was
                    await send(start)
                    passing = True
                await send(message)
                return
            chunks.append(message.get("body", b""))
            if message.get("more_body"):
                return
            body = b"".join(chunks)
            headers = [(k, v) for k, v in start.get("headers") or () if k.lower() != b"vary"]
            headers.append((b"vary", b"Accept-Encoding"))
            if gz and len(body) >= GZIP_MIN:
                body = await asyncio.to_thread(gzip.compress, body, 5)
                headers = [(k, v) for k, v in headers if k.lower() != b"content-length"]
                headers += [(b"content-encoding", b"gzip"), (b"content-length", str(len(body)).encode())]
            await send(start | {"headers": headers})
            await send({"type": "http.response.body", "body": body, "more_body": False})

        await self.app(scope, receive, wrapped)


# the home-screen manifest (§4.5 *On the home screen*, TD-1299): served as the type a browser installs from
mimetypes.add_type("application/manifest+json", ".webmanifest")


class _Static(StaticFiles):
    """A static file whose URL carries its `?v=` hash (`static_url`) is kept a year and never
    revalidated; one without it is revalidated on each load against its ETag (§4.5 *Page loads*,
    *Cached*, TD-880)."""

    async def get_response(self, path: str, scope: Any) -> Response:
        response = await super().get_response(path, scope)
        hashed = any(k == "v" and v for k, v in parse_qsl(scope.get("query_string", b"").decode("latin-1")))
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if hashed else "no-cache"
        return response


def render_card(v: dict[str, Any]) -> str:
    return templates.get_template("card.html").render(s=v)


def load_parts(
    groups: list[dict[str, Any]] | None,
    sessions: Sequence[dict[str, Any]] = (),
    ro: Any = None,
    numbers: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """What a Sessions or Repo page's template prints of its layout: each item by `render_heads` (`items`) and each
    card by `render_card` (`cards`), the calls a making uses, with a digest of each (`sums`, the page's
    `#drawnsums`; §4.5 *What a page that has just loaded does with its stream's first message*, TD-4830). The cards
    are the items' members', or on the flat page (`groups` None) the `sessions`. `ro`, the Sessions page's rollup, is
    digested as `heads` renders it and printed with the page's three `numbers`."""
    views = sessions if groups is None else [m for g in groups for m in g.get("members") or ()]
    cards = {v["id"]: render_card(v) for v in views}
    heads = render_heads(groups)
    parts: dict[str, Any] = {"cards": cards, "items": heads}
    plain = None
    if ro is not None:
        sheet = templates.get_template("rollup.html")
        plain = sheet.render(ro=ro)
        parts["rollup_html"] = sheet.render(ro=ro, **(numbers or {}))
    parts["sums"] = load_sums(heads, cards, plain)
    return parts


def with_size_line(heads: list[dict[str, Any]], size: Any) -> list[dict[str, Any]]:
    """The Repo page's items with its size line inside the repo's line (§4.5 screen 11 *The size line*): added after
    the line's digest is taken, since it is the page's own and no stream sends it (TD-4830)."""
    tail = templates.get_template("size_line.html").render(size_line=size)
    return [
        {**g, "html": "".join((g["html"].rstrip().removesuffix("</div>"), tail, "\n</div>"))}
        if g["kind"] == "repo"
        else g
        for g in heads
    ]


def render_heads(groups: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    """The groups as a delta carries them (§4.5a **team groups**): each header, summary, Repo facet and + card
    rendered, the client swapping them in place; `None` is the flat page."""
    if groups is None:
        return None
    head = templates.get_template("group_head.html")
    summary = templates.get_template("team_summary.html")
    facet = templates.get_template("repo_facet.html")
    plus = templates.get_template("plus_card.html")
    lanecount = templates.get_template("lanecount.html").module.span
    # a project heading and a repo's line (§4.9 *The Sessions page*, TD-725): no cards, their markup whole
    lines = {"heading": templates.get_template("project_head.html"), "repo": templates.get_template("repo_line.html")}
    return [
        {"kind": g["kind"], "key": g["key"], "team": "", "html": lines[g["kind"]].render(g=g)}
        if g.get("kind") in lines
        else {
            "kind": g.get("kind", "team"),
            "key": g.get("key", g["team"]),
            "repo": g.get("repo", ""),
            "project": g.get("project", ""),
            "team": g["team"],
            "manager": (g["manager"] or {}).get("id", ""),
            "live": g["live"],  # what the fold's default keys on: nothing live opens folded (TD-194)
            "ids": g["ids"],
            "html": head.render(g=g),
            # the summary's facets (TD-176 slice 3), swapped by the client as the header is
            "summary": summary.render(g=g) if g.get("summary") and g["summary"].get("drawn") else "",
            # the summary's Repo facet, a part of its own (TD-4849): the summary holds its empty place
            "facet": facet.render(m=g["summary"], on_line=True)
            if g.get("summary") and "repo" in (g["summary"].get("drawn") or ())
            else "",
            # the team's + card (§4.5a *team card: + card*, TD-379): put in by the client when missing
            "plus": plus.render(g=g) if g["team"] and g.get("plus") else "",
            # each member's lane count, by id (TD-484): a claim or a ledger change moves its siblings'
            # counts too, so every delta patches every pill; "" takes the count away
            "lanes": {m["id"]: str(lanecount(m.get("lane_count"))) for m in g.get("members") or []}
            if g.get("summary")
            else {},
        }
        for g in groups
    ]


def refill(held: dict[str, Any], new: Mapping[str, Any]) -> None:
    """`held` made `new` in place, never emptied on the way: a view built on a worker thread (TD-670)
    reads it while the loop refills it, and a `clear()` first would draw that view without its marks."""
    for k in set(held) - set(new):
        held.pop(k, None)
    held.update(new)


def _brief_row(b: Mapping[str, Any]) -> dict[str, Any]:
    """A brief as a Briefs page row draws it (§4.5 screen 16 *Briefs*): its own values, the line it opens with (a
    heading's marks dropped) and its word count."""
    text = str(b.get("text") or "")
    first = next((ln.strip() for ln in text.splitlines() if ln.strip() and ln.strip() != "---"), "")
    return {
        **b,
        "opens": first.lstrip("#").strip(),
        "words": sum(1 for w in text.split() if any(c.isalnum() for c in w)),
    }


def _shown_folder(folder: str, home: str) -> str:
    """A folder as the Tools page draws it, `~` for the person's home; with no `home`, a node's, as it is."""
    if not home:
        return folder
    if folder == home:
        return "~"
    return "~" + folder[len(home) :] if folder.startswith(home + "/") else folder


LOGIN_WARNINGS = {
    "billing_mismatch": "its billing is not what the tool records",
    "env_key": "one key from the environment signs in every Gemini login here: their reserves bind nothing in common",
    "moved_while_running": "moved to another account while a session runs on it",
}


def price_fills(weights: Mapping[str, Any], families: list[str]) -> list[dict[str, str]]:
    """The Settings page's weights a login's **prices** offer as a fill-in (design §4.2b *A login's Settings*, §5
    `spend.weights`): each weight whose model name holds one of the login's account's families between dashes
    (`claude-opus-5-5` for `opus`, `gemini-2.5-flash-lite` for `flash-lite`), as `{model, prices}`, the prices as the
    form's text; none where no family is read or none matches, since another model's prices would be the wrong number
    one press away. `as_of` is a date, not a weight."""
    rows = {str(k): v for k, v in weights.items() if k != "as_of" and isinstance(v, dict)}
    fams = [f"-{str(f).lower()}-" for f in families if f]
    mine = {k for k in rows if any(f in f"-{k.lower()}-" for f in fams)}
    return [{"model": k, "prices": _setting_text(rows[k])} for k in sorted(mine)]


def login_tree(card: dict[str, Any], home: str, weights: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """A tool card's logins as the Tools page draws them on a switched host (design §4.2b *The page*, TD-1974): each
    account with its logins under it, then *Not signed in* (the logins with no identity to read), then the logins
    signed in whose account is still to be named. Each login carries its folder as drawn, its state's words (*limited
    till 17:50*, its account at a cap, TD-1975) and its warnings' words."""
    for lg in card.get("logins") or []:
        lg["shown"] = _shown_folder(str(lg.get("folder") or ""), home)
        lg["said"] = logins.state_said(lg)  # §4.2b *A login's state*, *limited till 17:50*
        lg["warned"] = [LOGIN_WARNINGS.get(w, w) for w in lg.get("warnings") or []]
        lg["form"] = {k: _setting_text(v) for k, v in (lg.get("settings") or {}).items()}  # the Settings form's values
        lg["form"]["pin"] = _setting_text(lg.get("pin"))
    fams = {a.get("key"): ((a.get("models") or {}).get("families") or []) for a in card.get("accounts") or []}
    for lg in card.get("logins") or []:
        lg["families"] = fams.get(lg.get("account")) or []  # a pin's choices: its account's families
        lg["fills"] = price_fills(weights or {}, lg["families"])  # prices' fill-in: the Settings page's weights
        lg["fill_id"] = f"fills-{card.get('adapter')}.{lg.get('name')}"  # unique: no tool or login name holds a `.`
    placed = logins.tree(card)
    accounts = [
        {**a["account"], "name": str(a["account"].get("key") or "").split(":", 1)[-1], "logins": a["logins"]}
        for a in placed["accounts"]
    ]
    return {"accounts": accounts, "unsigned": placed["unsigned"], "naming": placed["naming"]}


def tools_part(got: dict[str, Any], home: str, weights: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """One host's `tools` read as its part of the Tools page draws it (design §4.2b *The page*): each card's short
    version and found rows, and on a switched host its login tree with each account's gauges. `home` is the person's on
    the home's host, whose folders are drawn from `~`; a node's are drawn whole."""
    from sessionorc import tools as tools_mod

    for c in [*got.get("tools", []), *got.get("not_ready", [])]:
        c["short"] = tools_mod.short_version(c.get("version"))
        for f in c.get("found", []):
            f["shown"] = _shown_folder(str(f.get("folder") or ""), home)
            # Add offers the reading where it can be taken: a found row is the tool's default home, which a
            # metered login may not use (§4.2a), so a metered reading is not chosen
            f["offer"] = f.get("billing") if f.get("billing") != "metered" else None
        if got.get("switched"):
            c["tree"] = login_tree(c, home, weights)
            # + Add login's prices for a metered login: every model of the tool, its account being unread (TD-3822)
            c["fills"] = price_fills(weights or {}, list(flow3.tool_families(str(c.get("adapter") or ""))))
            for acct in c["tree"]["accounts"]:  # its gauges as the read fills them (§4.2b *The gauge*)
                acct["gauge"] = setmod.gauge_view(acct.get("gauges"), acct.get("billing"))
                acct["gauge"]["each"] = ", ".join(
                    f"{lg.get('name')} {(lg.get('settings') or {}).get('billing') or 'not set'}"
                    for lg in acct["logins"]
                )
    return got


def _signs_in_inside(tool: str, billing: str | None) -> bool:
    """Whether the tool's sign-in command for a login billed so is the tool itself, signed in from inside it."""
    try:
        return len(adapters.get(tool).signin_command(billing)) == 1
    except Exception:  # noqa: BLE001 — an adapter this page cannot ask: the general words
        return False


def tools_shell_line(got: Mapping[str, Any], sid: str) -> dict[str, Any] | None:
    """What a login's tools shell says over its terminal (design §4.5a *Focus: a login's tools shell*, TD-3822), from
    the `tools` read: `{login, tool, signed, done, said}` — `signed` once the login reads signed in, `done` where
    nothing is left to do on Tools. None for a session that is no login's tools shell, or whose login the read does
    not draw."""
    if not naming.is_tools(sid):
        return None
    for c in got.get("tools") or []:
        for lg in c.get("logins") or []:
            if naming.tools_id(str(c.get("adapter")), str(lg.get("name"))) != sid:
                continue
            name, tool = str(lg.get("label") or lg.get("name")), str(c.get("label") or c.get("adapter"))
            state = lg.get("state")
            signed = state in logins.SIGNED_IN
            if not signed and _signs_in_inside(str(c.get("adapter")), (lg.get("settings") or {}).get("billing")):
                said = (
                    f"Press Enter in the terminal to start {tool} and sign in there: type /login if it does not ask. "
                    "Then quit it. This line changes once you are signed in."
                )
            elif not signed:
                said = (
                    "Press Enter in the terminal to run the command, then follow what it prints: open its link, and "
                    "paste the code back here if the page gives you one. This line changes once you are signed in."
                )
            elif state == "name_account":
                said = "Signed in. One step is left: on Tools, name the account this login is under."
            elif lg.get("mismatch"):
                said = "Signed in, but not as its account's other logins are. On Tools, name its account."
            else:
                said = "Signed in. There is nothing more to do in this terminal."
            done = signed and state != "name_account" and not lg.get("mismatch")
            return {"login": name, "tool": tool, "signed": signed, "done": done, "said": said}
    return None


def node_part(
    name: str, got: dict[str, Any] | HTTPException, weights: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """A node's part of the Tools page (design §4.2b *The page's section for a node*, TD-2767), from the home's
    `tools {host}` answer: `{node, why}` alone where there is no report to draw, else `t`, its read as `tools_part`
    makes it, `ago` since it reported and, its link down, `since` when."""
    from sessionorc import tools as tools_mod

    if isinstance(got, HTTPException):
        return {"node": name, "why": f"{name}: its logins could not be read: {got.detail}"}
    if why := tools_mod.unreported(got):
        never = got.get("reported") is False and got.get("switched") is not False
        more = ": its link is down, or its host agent predates the report" if never else ""
        return {"node": name, "why": why + more}
    link, now = got.get("link") or {}, datetime.now(UTC)
    since = instant(link.get("since"))
    return {
        "node": name,
        "t": tools_part(got, "", weights),
        "ago": _age(got.get("passed_at"), now) or "0s",
        "down": not link.get("up"),
        "since": usage_clock(since, now) if since else "the home started",
        "link_why": link.get("why") or "",
    }


def gauges_once(parts: list[dict[str, Any]]) -> None:
    """An account's gauge and keep back are drawn once, in the first part that draws the account — `parts` as the page
    orders them, the home's first — and every later part's card names that host instead (§4.2b)."""
    drawn: dict[str, str] = {}
    for t in parts:
        for c in t.get("tools") or []:
            for acct in (c.get("tree") or {}).get("accounts") or []:
                under = drawn.setdefault(str(acct.get("key")), str(t.get("host")))
                if under != str(t.get("host")):
                    acct["gauge_under"] = under


def unattended_once(parts: list[dict[str, Any]], home: str) -> None:
    """A tool's line for what it lacks for unattended work is drawn once, in the first part that draws it — `parts` as
    the page orders them, the home's first — since the OK is the tool's on every host (§4.2b *The page*)."""
    drawn: set[str] = set()
    for t in parts:
        for c in t.get("tools") or []:
            tool = str(c.get("adapter"))
            if tool not in drawn and (line := unattended_mod.page_line(c.get("unattended"), home)):
                c["ok_line"] = line
                drawn.add(tool)


async def node_tools(call: Any) -> list[tuple[str, dict[str, Any] | HTTPException]]:
    """The home's `tools {host}` read of each node of its `hosts.yml`, by name (§4.2b *A node's logins*); none at a
    node, whose page is its own host's. A read that is refused is handed back in its node's place."""
    if await asyncio.to_thread(hosts.is_node):
        return []

    async def one(name: str) -> dict[str, Any] | HTTPException:
        try:
            return await call("tools", host=name)
        except HTTPException as e:
            return e

    here = host_name()
    names = sorted((n for n in await asyncio.to_thread(hosts.nodes) if n != here), key=str.casefold)
    return list(zip(names, await asyncio.gather(*(one(n) for n in names)), strict=True))


def _setting_text(v: Any) -> str:
    """A setting's value as the Settings form shows it, text that reads back as the same value: a list or a mapping
    as JSON (which YAML reads), a number as its digits, unset empty."""
    if v is None:
        return ""
    return json.dumps(v) if isinstance(v, list | dict) else str(v)


LOGIN_SETTINGS = ("billing", "prices", "extra_args", "unattended_args", "permission_wait", "pin")


def settings_writes(changes: dict[str, Any], billing: str | None) -> list[tuple[str, Any]]:
    """A login's Settings form as its writes (design §4.2b *Controls and verbs*, TD-1974): each changed key's text read
    as YAML, as `ao login set` reads it (a list, a mapping and a number say what they are; empty clears), in an order
    no write of the press refuses for another: prices cleared before a billing that drops them, set after one that
    takes them. `billing` is the login's as the page read it. A key that is not a setting, or text that does not read
    as a value, is a 400 naming it."""
    import yaml

    out: dict[str, Any] = {}
    for k, text in changes.items():
        if k not in LOGIN_SETTINGS:
            raise HTTPException(400, f"{k!r} is not a login's setting ({', '.join(LOGIN_SETTINGS)})")
        text = "" if text is None else str(text)
        try:
            out[k] = yaml.safe_load(text) if text.strip() else None
        except yaml.YAMLError:
            raise HTTPException(400, f"{k}: {text!r} does not read as a value") from None
    to_metered = out.get("billing", billing) == "metered" and billing != "metered"
    first = ["prices"] if "prices" in out and not to_metered else []
    order = [*first, "billing", *[k for k in LOGIN_SETTINGS if k not in ("billing", *first)]]
    return [(k, out[k]) for k in order if k in out]


async def agent_call(method: str, **params: Any) -> Any:
    """One host-agent RPC as the page makes it: down is a 503, a refusal a 400."""
    try:
        with timing.step(f"rpc_{method}", nests=False):  # a page's `Server-Timing` (§4.5 *Page loads*, TD-881)
            async with LocalClient() as c:
                return await c.call(method, **params)
    except AgentUnavailable as e:
        raise HTTPException(503, f"host agent unreachable: {e}") from e
    except AgentError as e:
        # a refusal the home marks `conflict` is a 409: the page read is stale (Go now's builds changed, §4.4 *Go now
        # lifts the design and its builds*, TD-2027). A press's operation that opened and failed within the page's
        # wait names itself (`op`, in `X-AO-Op`), so its line ends at the target's next operation (§4.4, TD-3199);
        # one whose failure may have written (`sent`) is a 503, a verdict unknown, as its `op` event would say
        op = str(e.data.get("op") or "")
        sent = bool(e.data.get("sent"))
        status = 503 if op and sent else 409 if e.data.get("conflict") else 400
        # `X-AO-Sent` says something may have been written, which a 503 alone does not (the host agent being down is
        # one too); a repeat of a press cut short or failed carries it with no operation (§4.5 *Not sent*, TD-3496)
        headers = {**({"X-AO-Op": op} if op else {}), **({"X-AO-Sent": "1"} if sent else {})}
        raise HTTPException(status, str(e), headers=headers or None) from e


def _lift_builds(body: dict[str, Any]) -> list[str]:
    """A lift press's `builds` (§4.4 *Go now lifts the design and its builds*, TD-2027): the held builds the button
    drew, an empty list where it drew a plain **Lift the hold** or sent none; never None, which is the CLI's."""
    raw = body.get("builds")
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(b, str) for b in raw):
        raise HTTPException(400, "builds is a list of entry ids")
    return [b.strip() for b in raw if b.strip()]


async def agent_call_ignored(method: str, **params: Any) -> tuple[Any, list[str]]:
    """`agent_call`'s twin for **Have a session do it**'s hand-off (§4.5 screen 12, TD-1660): one RPC answering
    `(result, ignored)`, `ignored` the parameters this call's reply says the host agent dropped (`LocalClient.ignored`,
    read per call). Down is the same 503; a refusal the same 400, carrying the client's list as its `ignored`."""
    c = LocalClient()
    try:
        async with c:
            got = await c.call(method, **params)
        return got, list(c.ignored)
    except AgentUnavailable as e:
        raise HTTPException(503, f"host agent unreachable: {e}") from e
    except AgentError as e:
        err = HTTPException(400, str(e))
        err.ignored = list(getattr(c, "ignored", []) or [])  # type: ignore[attr-defined]
        raise err from e


# **Have a session do it**'s hand-off (TD-1660): two presses of one line are serialised, per `(repo, key)`
_HAND_LOCKS: dict[tuple[str, str], asyncio.Lock] = {}
# **Start session**'s presses on one entry are serialised (§4.5 screen 12 *Beside another holder*, TD-1984), per
# `qid(repo, ref)`: two racing presses start one session, the second opening the first
_START_LOCKS: dict[str, asyncio.Lock] = {}
HAND_OLDER = "the host agent is older than this page (it does not know find_only): promote it"
HAND_UNCHECKED = "could not check whether this was handed: {words}"


# a refusal that says the line is closed already: `workorders.NO_LINE`'s, or a closed item's (a v3 board reads the
# archive first: *<ref> was closed <date>: …*, ledgerboard v3.0, TD-1881). One pattern, read here by `_no_line` and by
# the page's **All done** (`data-closed`, TD-3497), so it is written in what both regex dialects read
_NO_LINE_HEAD, _, _NO_LINE_TAIL = workorders.NO_LINE.partition("{ref}")
CLOSED_LINE = f"^{re.escape(_NO_LINE_HEAD)}.*{re.escape(_NO_LINE_TAIL)}| was closed .*{re.escape(board_mod.MOVED)}"
templates.env.globals["closed_line"] = CLOSED_LINE
templates.env.globals["attach_command"] = attach_command
# …and the grouped steps' **All done** on a moved repo's lines too, whose refusals say the entry no longer asks
# (§4.5 screen 12 *The grouped steps*, TD-4092): `agent_inbox._moved_decide`'s two
CLOSED_STEP = f"{CLOSED_LINE}|no longer waits on you in .* ledger| no longer asks in .* ledger"
templates.env.globals["closed_step"] = CLOSED_STEP
templates.env.globals["find_script_url"] = find_mod.script_url  # every settings page's find box (§4.5a, TD-4127)
templates.env.globals["find_info"] = find_mod.INFO


def _no_line(words: str) -> bool:
    """Whether a refusal says the line closed or was reworded since it was read (`CLOSED_LINE`)."""
    return re.search(CLOSED_LINE, str(words)) is not None


def _still_running(got: Any) -> dict[str, Any] | None:
    """A page's press the home answered *running* (§4.4 *A press is an operation*): `{op, state, started}` of it, to
    answer the page with, or None for any other answer (a record's `state` is never `running` beside an `op`)."""
    if isinstance(got, dict) and got.get("state") == "running" and got.get("op"):
        return {"op": got["op"], "state": "running", "started": got.get("started") or ""}
    return None


# the Start session presses under way by entry (`qid`), each `(operation, the running answer)`: the one-press-per-entry
# lock is let go at the *running* answer, so a second press meets the start here and waits on the same operation
_STARTING: dict[str, tuple[str, dict[str, Any]]] = {}


async def _marks_after_ops(home_reading: Callable[..., Awaitable[Any]], ops: list[dict[str, Any]]) -> None:
    """A team's Start that has ended (§4.4 *A press is an operation*, TD-4309): the started marks are read again
    before any page hears of it, since the pressing page reads its team again on the end."""
    if any(o.get("kind") == "team_mark" and o.get("state") in ("done", "failed") for o in ops):
        await home_reading(fresh=True)


def _press_args(body: Mapping[str, Any]) -> dict[str, Any]:
    """A page's press as an operation (§4.4 *A press is an operation*, TD-3193): the `id` it made, the wait it names
    (seconds; the page's 150 ms) and the pressed row's signature as the row carried it, passed to the RPC as they
    came; none where the page sent no `op`, which is then answered at the end."""
    oid = str(body.get("op") or "").strip()
    if not oid:
        return {}
    try:
        wait = min(max(float(body.get("wait") if body.get("wait") is not None else 0.15), 0.0), 5.0)
    except (TypeError, ValueError):
        wait = 0.15
    return {"op": oid[:64], "wait": wait, "was": str(body.get("was") or "")[:64]}


def _log_sends(body: Mapping[str, Any]) -> None:
    """design §4.5 *After an answer*: a held answer's request says what sent it and every earlier send of it, each
    with how long ago it began (`sends`, `[[by, ms], …]`), so the log tells a send that arrived late from one that
    never did (TD-4405)."""
    sends = body.get("sends")
    if not isinstance(sends, list) or not sends:
        return
    said = [
        f"{str(s[0])[:8]} {s[1] / 1000:.1f} s ago"
        for s in sends[-8:]
        if isinstance(s, list) and len(s) == 2 and isinstance(s[1], (int, float))
    ]
    log.info("answer %s arrived; sent by %s", str(body.get("op") or "")[:64], ", ".join(said))


def _row_line(body: Mapping[str, Any]) -> int | None:
    """A board press's `line`, where the row still sends one (a v2 board's), else None: a v3 item has no line, and
    its `key` names it (ledgerboard v3.0, TD-1881)."""
    try:
        return int(body.get("line"))
    except (TypeError, ValueError):
        return None


def board_root_of(board: str) -> str:
    """The registered checkout whose board `board` is, or '' (the agent's own lookup, `_board_root`, refuses it)."""
    want = Path(board).expanduser().resolve()
    roots = [Path(r) for r in hosts.local_host().repos()]
    return next((str(r) for r in roots if (r / workorders.board_rel(r)).resolve() == want), "")


def _relay_text(repo: str, key: str, found: Mapping[str, Any]) -> str:
    """The handed ask's text (§4.5 screen 12 *Have a session do it*, TD-1660): the *Relayed from* line, then the
    line's own text, then its Context where it has one."""
    who = f"session {found['session']}" if found.get("session") else "a session"
    lead = f"Relayed from {repo}'s board ({key}): {who} wrote it and the person pressed Have a session do it"
    if refs := [str(r) for r in found.get("context_refs") or () if str(r).strip()]:
        lead += f"; context: {', '.join(refs)}"
    if found.get("due"):
        lead += f"; due {found['due']}"
    out = f"{lead}\n{found.get('text') or ''}"
    return out + (f"\n\n{found['context']}" if found.get("context") else "")


async def board_hand(call: Any, facts: Any, body: Mapping[str, Any]) -> dict[str, Any]:  # noqa: C901 — TD-3732
    """**Have a session do it** on an `act` line naming its `Doer:` (§4.5 screen 12 *Three verbs: Have a session do
    it*, TD-1660): `{board, line, text, key}` handed straight to the doer's techlead seat, the line closed Done
    naming the ask — or, where the doer does not resolve or anything refuses before the send, TD-1624's press
    (the decide write-back). Answers `{ok, end, toast, red, ...}`, `end` *taken* or *fallback*; a row that comes
    back open is an HTTP error carrying its words. `call` is the page's RPC; `facts` is `Readings.repo_facts`."""
    board, key = (str(body.get(k) or "").strip() for k in ("board", "key"))
    text = str(body.get("text") or "")  # word for word, as `board_edit` matches it
    line = _row_line(body)
    if not board or not text.strip() or not key:
        raise HTTPException(400, "Have a session do it names the board, the item's text and its key")
    root = await asyncio.to_thread(board_root_of, board)
    if not root:
        raise HTTPException(400, f"{board} is not the board of a repo this host knows (its repos registry)")
    repo = Path(root).name
    stored = f"{repo}:{key}"

    async def look() -> dict[str, Any] | None:
        try:
            got, _ign = await agent_call_ignored("entry_add", key=stored, find_only=True)
        except HTTPException as e:
            words = HAND_OLDER if "find_only" in (getattr(e, "ignored", None) or []) else str(e.detail)
            raise HTTPException(e.status_code, HAND_UNCHECKED.format(words=words)) from None
        return got if isinstance(got, dict) and got.get("existing") else None

    async def done(ask: str, doer: str, keyless: bool, older: str = "") -> dict[str, Any]:
        try:
            got = await call("board_edit", board=board, line=line, text=text, action="done", key=key,
                             why=f"handed to {doer}: {ask}")  # fmt: skip
        except HTTPException as e:
            if e.status_code == 400 and _no_line(str(e.detail)):
                got = {}  # the first Done landed, or someone closed it meanwhile: taken (TD-1708)
            elif keyless and e.status_code == 400:
                raise HTTPException(409, f"sent without its key: {ask} — a second press would send it again; "
                                         f"mark the line Done: {e.detail}") from None  # fmt: skip
            elif keyless:
                words = f"sent without its key: {ask} — the line may still be open; a second press would send it again"
                raise HTTPException(e.status_code, f"{words}: {e.detail}") from None
            else:
                raise HTTPException(409 if e.status_code == 400 else e.status_code,
                                    f"handed to {doer} — the line is still open: {e.detail}") from None  # fmt: skip
        toast = (f"handed to {doer} — sent without its key (the host agent is older than this page): {ask}"
                 if keyless else f"handed to {doer}" + (f" {older}" if older else ""))  # fmt: skip
        return {"ok": True, "end": "taken", "toast": toast, "red": keyless, "id": ask, "doer": doer,
                **(got if isinstance(got, dict) else {})}  # fmt: skip

    async def fallback(words: str) -> dict[str, Any]:
        org, _notes = await asyncio.to_thread(org_here)
        if why := await asyncio.to_thread(road_refusal, org, root, "session", host_name()):
            raise HTTPException(409, f"{words}; {why}" if words else why)
        try:
            got = await call("board_edit", board=board, line=line, text=text, action="decide", key=key,
                             answer=board_mod.HAVE_A_SESSION, answers=[])  # fmt: skip
        except HTTPException as e:
            if e.status_code != 400:
                raise
            raise HTTPException(409, f"{words}; {e.detail}" if words else str(e.detail)) from None
        toast = f"sent to {repo}'s lane" + (f": {words}" if words else "")
        return {"ok": True, "end": "fallback", "toast": toast, "red": False, **(got if isinstance(got, dict) else {})}

    lock = _HAND_LOCKS.setdefault((repo, key), asyncio.Lock())
    async with lock:
        # 0. the look: a handed ask of this line's key, open or settled, is only its Done to retry
        if (had := await look()) is not None:
            return await done(str(had["id"]), str(had.get("doer") or ""), keyless=False)
        # 1. the line as found on origin's head, with its doer
        try:
            found = await call("board_find", board=board, line=line, key=key)
        except HTTPException as e:
            if e.status_code != 400:
                raise
            return await fallback(str(e.detail))
        doer = str(found.get("doer") or "")
        # 2. the doer resolved, by the function the draw reads
        org, _notes = await asyncio.to_thread(org_here)
        declared = await declared_teams(facts)
        records = await call("list") if await asyncio.to_thread(teamstore.first_shape_off) else []
        target = await asyncio.to_thread(doer_target, org, root, doer, host_name(), declared, records)
        if target is None:
            return await fallback(f"{doer} does not resolve to a techlead seat")
        if target.get("own"):
            return await fallback("")
        # 3. the send
        refs = [r if "#" in r else f"{repo}#{r}" for r in (str(x) for x in found.get("refs") or ()) if r.strip()]
        try:
            got, ignored = await agent_call_ignored(
                "entry_add",
                repo=target["root"],
                type="debt",
                text=_relay_text(repo, key, found),
                teams=[{"team": t["team"], "seat": t["seat"]} for t in target["teams"]],
                team=target["team"],
                refs=refs,
                key=stored,
                doer=doer,
            )
        except HTTPException as e:
            if e.status_code != 400:
                raise HTTPException(e.status_code, f"the hand-off may have been sent: {e.detail}") from None
            if await look() is not None:  # an error answer cannot say whether the ask landed
                raise HTTPException(409, f"the hand-off may have been sent: {e.detail}") from None
            return await fallback(str(e.detail))
        if "key" in ignored:
            return await done(str(got["id"]), doer, keyless=True)
        older = ("(the host agent is older than this page: refs or doer not stored)"
                 if {"refs", "doer"} & set(ignored) else "")  # fmt: skip
        return await done(str(got["id"]), doer, keyless=False, older=older)


async def declared_teams(facts: Any) -> dict[str, list[str]]:
    """Each checkout root → its ledger's declared teams, from the repo facts (`{}` where they cannot be read)."""
    try:
        rows = (await facts())[0]
    except Exception:  # noqa: BLE001 — no facts reads as no declared order, never a failed press
        return {}
    return declared_of(rows)


def declared_of(rows: Any) -> dict[str, list[str]]:
    """Each checkout root → its ledger's declared teams, from the `repos` reading (`declared_teams`' read, which the
    board's draw makes from the reading it already holds, TD-1660)."""
    out: dict[str, list[str]] = {}
    if not isinstance(rows, Mapping):
        return out
    for v in (rows or {}).values():
        if isinstance(v, dict) and v.get("root"):
            led = v.get("ledger") or {}
            out[str(Path(str(v["root"])).expanduser().resolve())] = list(led.get("declared_teams") or ())
    return out


async def paths_for(call: Any, body: dict[str, Any]) -> dict[str, Any]:  # noqa: C901 — TD-3732
    """`POST /api/paths` (§4.6 *A path in the Inbox and the Queue is a link too*, TD-1108): the runs one
    item names, resolved by its context — `id:<record id>` on that record's host against its `cwd` then its
    `dir`, `repo:<root>` against that checkout at the home, `home` for absolute and `~/` runs alone — with
    the context's editor file form. The grammar and the bounds are a 400 before anything is read; a forgotten
    record or an unregistered repo is a 200 that says `refused`, every run `null`; anything else that fails
    is the RPC's own non-200, so the page caches nothing."""
    runs, ctx = body.get("runs"), body.get("ctx")
    if not isinstance(runs, list) or not all(isinstance(r, str) for r in runs):
        raise HTTPException(400, "paths takes runs, a list of strings (design §4.6)")
    if len(runs) > PATHS_RUNS_MAX or any(len(r) > PATHS_RUN_CHARS for r in runs):
        raise HTTPException(400, f"paths: at most {PATHS_RUNS_MAX} runs of {PATHS_RUN_CHARS} characters (design §4.6)")
    kind, colon, rest = ctx.partition(":") if isinstance(ctx, str) else ("", "", "")
    if not ((kind == "home" and not colon) or (kind in ("id", "repo") and rest)):
        raise HTTPException(400, f"paths: ctx is id:<record>, repo:<root> or home, not {ctx!r} (design §4.6)")
    fl = uiconf.file_link()
    out: dict[str, Any] = {"label": uiconf.open_in().label, "file": None, "wait": fl["wait"]}
    none = dict.fromkeys(runs)
    if kind == "id":
        try:
            s = await call("get", id=rest)
        except HTTPException as e:
            if e.status_code != 400:
                raise
            return {**out, "paths": none, "refused": str(e.detail)}
        ed, reach = record_editor(s)
        if not ed or not (form := editor_file(reach)):
            return {**out, "paths": none}  # no file form: its host is never asked
        got = (await call("paths", id=rest, runs=runs))["paths"]
        # the folder sent first: the Session card's, or for a path under `cwd_root` by the deeper-root rule
        # that folder's, built by the same `editor_link` through the same reach (§4.6, TD-1988)
        cwd = editor_link(str(s.get("cwd_root") or ""), reach) if s.get("cwd_root") else None

        def first(p: str) -> str | None:
            if not fl["folder_first"]:
                return None
            return cwd["url"] if cwd and under_cwd_root(p, s) else ed["url"]

        return {
            **out,
            "file": form,
            "paths": {r: {"path": p, "folder": first(p)} if p else None for r, p in got.items()},
        }
    if not (form := editor_file()):
        return {**out, "paths": none}
    if kind == "repo":

        def registered() -> bool:  # two file reads and a realpath each: off the loop
            try:
                real = os.path.realpath(os.path.expanduser(rest))
                return real in {os.path.realpath(os.path.expanduser(r)) for r in hosts.local_host().repos()}
            except (OSError, ValueError, RuntimeError):
                return False

        if not await asyncio.to_thread(registered):
            return {**out, "paths": none, "refused": f"{rest} is no checkout in the repos registry"}
        got = (await call("paths", repo=rest, runs=runs))["paths"]
    else:
        got = (await call("paths", runs=runs))["paths"]

    def folder(path: str) -> str | None:
        root = checkout_of(path) if fl["folder_first"] else ""
        ed = editor_link(root) if root else None
        return ed["url"] if ed else None

    return {**out, "file": form, "paths": {r: {"path": p, "folder": folder(p)} if p else None for r, p in got.items()}}


def not_own_shell(rec: dict[str, Any], name: str, directory: str) -> str | None:
    """Why the live record holding `<session>-shell` is not the person's own shell in `directory`, or
    None when it is (design §4.5a *Focus: Open shell here*, TD-810): `mail.person_shell`'s test — a
    `shell`, interactive, no role, no controllers; a team badge is no bar (TD-821) — read on the
    record's view, and the same directory. The words are the press's refusal."""
    who, cure = rec.get("id") or name, "close it, or open a shell from its Focus"
    if rec.get("adapter") != "shell":
        return f"{name} is held by {who}, which is not a shell — close it, or pick another name"
    if ctl := rec.get("controllers"):
        return f"{name} is a shell with controllers {', '.join(ctl)} — not your own; {cure}"
    if rec.get("unattended"):
        return f"{name} is a shell run unattended — not your own; {cure}"
    if rec.get("role"):
        return f"{name} is a shell with a role — not your own; {cure}"
    if os.path.normpath(str(rec.get("dir") or "")) != os.path.normpath(directory):
        return f"{name} is held by a shell in {rec.get('dir')} — {cure}"
    return None


# One `repos` reading per page request (TD-739): the reading is the repos' whole facts — 1.3 MB on
# the live home, ~40 ms a read — and a page asked for it two or three times (the board, the state
# rows, the ledger's rows). The http middleware gives each request its own memo; a reader with none
# (`ao inbox --counts`) reads each time, and a memo older than `REPOS_MEMO_TTL` is read again, so a
# long-lived request never holds a stale one.
_REPOS_MEMO: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("repos_memo", default=None)
REPOS_MEMO_TTL = 2.0
# set inside the rows' build (TD-3192): there the board's and the ledger's reads derive, and everywhere else in a
# process that keeps the rows they read what the build kept
_DERIVING: contextvars.ContextVar[bool] = contextvars.ContextVar("rows_deriving", default=False)
# the reads a rows' build makes together, as they answered, `(ok, answer or failure)` by `_asked_key` (§4.4, TD-4156)
_ASKED: contextvars.ContextVar[dict[tuple[str, str], tuple[bool, Any]] | None] = contextvars.ContextVar(
    "rows_asked", default=None
)


# the build's answers a Queue or card page draws from beside `list` (§4.5 *The Queue's own time* item 6, TD-4893)
_KEPT_ANSWERS = ("host", "usage", "gate", "whoami", "intake")


def _asked_key(method: str, params: Mapping[str, Any]) -> tuple[str, str]:
    """A read's name among those a build makes together. `watching` is no part of it: it only tells the home that
    someone looks and changes nothing in the answer."""
    return method, json.dumps({k: v for k, v in params.items() if k != "watching"}, sort_keys=True, default=str)


# the counts a request's reads of the kept rows wait for (TD-3217): the page's last press's, and a `queue` reading's
# the request read (`wait_for_queue`)
_ROWS_AT: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("rows_at", default=None)
# one request's bound on its waits for the kept rows (TD-3217): the http middleware gives each request a box of its
# own, whose deadline its first wait sets, so a request that reads the kept rows more than once waits `rows.WAIT` in
# all, never once a read; a reader with none (the keeper's recount) waits `rows.WAIT` a read
_ROWS_DEADLINE: contextvars.ContextVar[dict[str, float] | None] = contextvars.ContextVar("rows_deadline", default=None)
# set where a read before a first build derives rather than answer *still loading* (TD-3217): `ao card`'s road
# through the UI and the top bar's counts, whose answers have no loading note to draw
_ROWS_DERIVE: contextvars.ContextVar[bool] = contextvars.ContextVar("rows_derive", default=False)
# inside the rows' build, what it has derived once already, which a second read in the same build takes (TD-3217)
_BUILT: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("rows_built", default=None)
# the press serial a request sends back (`press=<n>`, TD-3262): the pressing page's own re-read, which alone waits for
# a build begun after its press; 0 for none, and no read waits on a serial it does not send
_ROWS_PRESS: contextvars.ContextVar[int] = contextvars.ContextVar("rows_press", default=0)


ROWS_LOADING_NOTE = "the rows are still loading — the page draws them once they are built"
templates.env.globals["rows_loading_note"] = ROWS_LOADING_NOTE


def rows_parts(got: Mapping[str, Any]) -> tuple[Any, Any]:
    """A rows reading's two comparisons (§4.5 *The Inbox's own time*, *Two revisions*; TD-3262): what moves `rev` —
    everything but each person's Inbox part, with its **card part** (the sections' rows a Queue card draws, each with
    its section, *Later*'s rows and `director_open`) — and the Inbox part, which moves `inbox_rev`: the sections and
    the rest of the Inbox's own rows. Both without the words a clock moves (`rows.CLOCK_KEYS`), where it compares
    the card part and the Inbox part."""
    rest: dict[str, Any] = {k: v for k, v in got.items() if k != "people"}
    people, inbox = {}, {}
    for name, mine in (got.get("people") or {}).items():
        sections = mine.get("sections") or {}
        card = {
            "rows": [(sec, e) for sec in INBOX_SECTIONS for e in sections.get(sec) or () if needs_mod.on_queue_page(e)],
            "later": mine.get("later"),
            "director_open": sections.get("director_open"),
        }
        people[name] = {
            **{k: v for k, v in mine.items() if k not in ("sections", "later", "inbox")},
            "cards": rows_mod.unclocked(card),
        }
        inbox[name] = rows_mod.unclocked({"sections": sections, "inbox": mine.get("inbox")})
    return {**rest, "people": people}, inbox


def rows_boxes(got: Mapping[str, Any], origin: str) -> inbox_boxes.Boxes:
    """The Inbox's boxes of a rows reading as the page with no pick draws them, its rail counted with none and each
    long list cut to its newest (§4.5 *The Inbox's own time*, TD-4820): what the keeper keeps beside the rows."""
    mine = got["people"][PERSON]
    part, sections = mine["inbox"], mine["sections"]
    rail = rail_counts(part["rail"], rail_picks({}), director_shown(part["director"], sections))
    return inbox_boxes.draw(sections, part["hz"], part["lf"], rail, origin, frozenset())


# The two routes that dispatch on an action (§4.5 *A press asks a build*, TD-3262): each action its handler takes,
# an action not here refused
SESSION_ROUTE, PERSON_ROUTE = "/api/sessions/{sid}/{action}", "/api/person/{action}"
SESSION_ACTIONS = (
    "allow",
    "deny",
    "kill",
    "close",
    "restart",
    "send",
    "wrapup",
    "mode",
    "keys",
    "shell-here",
    "drop",
    "start",
    "stop",
    "grants",
    "controllers",
    "message",
    "reply",
    "unmail",
    "remove",
    "seen",
)
PERSON_ACTIONS = (
    "pause",
    "resume",
    "gowithit",
    "notclear",
    "snooze",
    "hand_look",
    "board",
    "ledger",
    "dismiss",
    "killed_dismiss",
    "notice_offer",
    "notice_dismiss",
    "pr_hand",
    "attention_snooze",
    "promote",
    "ci_rerun",
    "suspend",
    "identity_log",
    "identity_ack",
    "reply",
    "unmail",
    "prefs_accept",
    "prefs_discard",
    "prefs_groom",
    "prefs_interview",
)
# the writes that take no press serial and ask no build: each comes many times a minute, or writes nothing a row draws
# that a record's own delta does not bring (§4.5 *A press asks a build*, `NO_WAIT`)
NO_WAIT = frozenset(
    {
        "session/seen",  # a visible Focus finding its session unseen: the record's delta moves its row
        "session/keys",  # a pane's keys
        "/api/paths",  # a path-link hover on an Inbox, Queue or Repo row, a read sent as a POST
        "/api/sessions/{sid}/paths",  # …and on Focus
        "/api/sessions/{sid}/attach",  # an attachment's pieces
        "/api/timing",  # the press figures' beacon
        "/api/flows/check",  # the checks
        "/api/tools/check",
        "/api/flows/save",  # the tools', flows', briefs' and built-ins' saves
        "/api/briefs/save",
        "/api/tools/install",
        "/api/tools/login/{verb}",
        "/api/tools/add",
        "/api/tools/account/label",
        "/api/tools/unattended",
        "/api/builtins/new",
        "/api/builtins/repo",
        "/api/builtins/{name}/set",
        "/api/builtins/{name}/delete",
    }
)


def _rec(p: Mapping[str, Any], _b: Mapping[str, Any], _k: Any) -> list[tuple[str, ...]]:
    return [("rec", str(p.get("sid") or ""))]


def _perm(p: Mapping[str, Any], b: Mapping[str, Any], _k: Any) -> list[tuple[str, ...]]:
    call = str(b.get("call") or "")  # the call the press answers: the row's own, never the next prompt's
    return [("perm", str(p.get("sid") or ""), call)] if call else []


def _ids(*keys: str) -> Callable[[Mapping[str, Any], Mapping[str, Any], Any], list[tuple[str, ...]]]:
    """The entries or trail rows a body names by id, under one of `keys` (a list or one id)."""

    def get(_p: Mapping[str, Any], b: Mapping[str, Any], _k: Any) -> list[tuple[str, ...]]:
        out: list[tuple[str, ...]] = []
        for k in keys:
            raw = b.get(k)
            out += [("id", str(x).strip()) for x in (raw if isinstance(raw, list) else [raw]) if str(x or "").strip()]
        return out

    return get


def _until(get: Callable[..., list[tuple[str, ...]]]) -> Callable[..., list[tuple[str, ...]]]:
    """A snooze with an `until` takes its row away; one with none (a snoozed row's *now*) puts one back."""
    return lambda p, b, k: get(p, b, k) if str(b.get("until") or "").strip() else []


def _alarm(_p: Mapping[str, Any], b: Mapping[str, Any], _k: Any) -> list[tuple[str, ...]]:
    sid = str(b.get("id") or "").strip()  # a record's list, or with none the host's own
    return [("row", sid, "alarm")] if sid else [("id", "host:alarm")]


def _reply(_p: Mapping[str, Any], b: Mapping[str, Any], kept: Any) -> list[tuple[str, ...]]:
    """A Reply or an answer holds its entry only where the press takes the row out of its section, as the kept Inbox
    part holds it when the press is answered: an open `ask` or `steer` under *Needs you* or *Steering*, which the reply
    closes, or a `blocked` outcome not yet replied under *Needs you*, which it sends to FYI. A reply on any other row —
    an FYI note, a closed question, an *answered for you* row's Overrule, an entry the part does not hold — holds
    nothing: its row stays, changed, and the pressing page's re-read draws it."""
    ref = str(b.get("reply_to") or "").strip()
    sections = ((((kept or {}).get("people") or {}).get(PERSON)) or {}).get("sections") or {}
    for sec in ("needs", "steering"):
        e = next((x for x in sections.get(sec) or () if not x.get("row") and str(x.get("id") or "") == ref), None)
        if e is None:
            continue
        if e.get("kind") in (*PERSON_ASK_KINDS, "steer") and entry_open(e):
            return [("id", ref)]
        if sec == "needs" and blocked_unreplied(e):
            return [("id", ref)]
    return []


def _notice(_p: Mapping[str, Any], b: Mapping[str, Any], _kept: Any) -> list[tuple[str, ...]]:
    """A notice's row, by its repo and its record: its `id` holds the reading's repo name, the press none."""
    root, key = str(b.get("root") or ""), str(b.get("key") or "")
    return [("notice", root, key)] if root and key else []


# What a press takes away, per action (§4.5 *What a press took away is held out*, TD-3262): `HOLDS[key](path params,
# body, the kept reading)` is the rows it holds out of every read until a build begun after it keeps a reading. Set
# only when the press is answered with a success.
HOLDS: dict[str, Callable[[Mapping[str, Any], Mapping[str, Any], Any], list[tuple[str, ...]]]] = {
    "session/allow": _perm,
    "session/deny": _perm,
    "session/kill": _rec,
    "session/close": _rec,
    "session/remove": _rec,  # Forget
    "session/restart": _rec,
    "/api/sessions/{sid}/resume": _rec,
    "/api/sessions/{sid}/switch_profile": _rec,
    "person/attention_snooze": _until(lambda _p, b, _k: [("row", str(b.get("id") or ""), str(b.get("kind") or ""))]),
    "person/identity_ack": _alarm,
    "person/identity_log": _alarm,
    "person/killed_dismiss": lambda _p, b, _k: [("id", str(b.get("key") or "").strip())] if b.get("key") else [],
    "person/notice_offer": _notice,
    "person/notice_dismiss": _notice,
    "person/pr_hand": lambda _p, b, _k: [("id", f"login_pr:{b.get('repo')}:{b.get('n')}")] if b.get("repo") else [],
    "person/dismiss": _ids("msg"),
    "person/unmail": _ids("msg"),
    "person/gowithit": _ids("msg"),
    "person/notclear": _ids("msg"),
    "person/snooze": _until(_ids("msg")),
    "person/reply": _reply,
}
# …and the presses that wait and hold nothing: their rows stay, changed, and the pressing page's re-read draws them —
# Re-run, Suspend, Promote, Pause, Resume, Send to reviewer, a send, a mode and every other write the app answers
WAITS = frozenset(
    {
        *(f"session/{a}" for a in SESSION_ACTIONS),
        *(f"person/{a}" for a in PERSON_ACTIONS),
        "/api/saved_prompts/new",
        "/new",
        "/shell",
        "/api/entry/attach",
        "/api/entry/add",
        "/api/entry/session",
        "/api/intake/act",
        "/api/intake/approve",
        "/api/rank/move",
        "/api/ledger/start",
        "/api/teams/{name}/start",
        "/api/teams/{name}/flow/apply",
        "/api/teams/{name}/members",
        "/api/teams/{name}/stop",
        "/api/teams/{name}/set",
        "/api/teams/{name}/switch",
        "/api/teams/new",
        "/api/teams/{name}/delete",
        "/api/director/brief",
        "/api/repos/{name}/homes",
        "/api/repos/{name}/about",
        "/api/settings/person",
        *(
            f"/api/settings/{k}"
            for k in (
                "usage",
                "settle",
                "keep",
                "spend",
                "sweep",
                "director",
                "suites",
                "max_age",
                "teams",
                "repos",
                "personal",
                "you",
                "notify",
                "notify_test",
                "push",
                "push_subscribe",
                "push_unsubscribe",
                "push_key",
            )
        ),
    }
    - NO_WAIT
    - set(HOLDS)
)


def press_key(route: Any, params: Mapping[str, Any]) -> str | None:
    """A write's key in `HOLDS`, `NO_WAIT` and `WAITS`: `session/<action>` and `person/<action>` for the two that
    dispatch on an action, else the route's path. None for no route (a 404)."""
    path = getattr(route, "path", None)
    if path is None:
        return None
    if path == SESSION_ROUTE:
        return f"session/{params.get('action')}"
    if path == PERSON_ROUTE:
        return f"person/{params.get('action')}"
    return str(path)


def rows_present(got: Mapping[str, Any], keys: Any) -> tuple[bool, bool]:
    """Whether a hold's rows stand in a kept reading (TD-3262): in the Inbox part, and in its card part."""
    sections = (((got.get("people") or {}).get(PERSON)) or {}).get("sections") or {}
    in_inbox = in_card = False
    for sec in INBOX_SECTIONS:
        for e in sections.get(sec) or ():
            if isinstance(e, Mapping) and held_row(e, keys):
                in_inbox = True
                in_card = in_card or needs_mod.on_queue_page(e)
    return in_inbox, in_card


def _rows_loading() -> dict[str, Any]:
    """What a read of the kept rows answers before a first build that has not come within its wait (§4.4 *The rows
    a page draws*, TD-3217): no row, and a note the page draws in their place — still loading, never a list's empty
    state; the page re-reads on the rows' `rev`. A fresh copy each time, as a kept read is."""
    return {
        "loading": True,
        "board": ([], ROWS_LOADING_NOTE),
        "people": {
            PERSON: {
                "ledger": {"n": 0, "groups": [], "entries": {}, "loading": True},
                "sections": inbox_sections([]),
                "later": [],
                "loading": True,
            }
        },
    }


def _pack(counts: Mapping[str, Any]) -> str:
    """A press's counts as a cookie's value: compact JSON, base64url, so no cookie quoting touches it."""
    return base64.urlsafe_b64encode(json.dumps(counts, separators=(",", ":")).encode()).decode().rstrip("=")


def _unpack(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()
    except ValueError:
        return None


def wait_for_queue(reading: Any) -> None:
    """A `queue` reading this request read: its reads of the kept rows wait for rows made from readings at or past
    the ones it was derived from, so a card never draws mail its cards are past (§4.4 *It is never behind a press*,
    TD-3217)."""
    if isinstance(reading, Mapping) and isinstance(reading.get("counts"), Mapping):
        _ROWS_AT.set(rows_mod.later(_ROWS_AT.get(), reading["counts"]))


# a burst of `usage` events (a session's report, the poll, a profile gone) is read once this long after the
# first: one `usage` and one `gate` for the burst, never a pair per event (TD-2509)
USAGE_SETTLE = 0.5

# What a page leaves out of the `repos` reading (the RPC's `omit`, design §4.4 *Repo facts*, TD-746):
# the parts no reader of the page draws — the ledger's month of history (`ledger.recent`, which only the
# host agent reads, to build `completed`), the fields of the month's PRs nothing marks (a card's report
# line and *TDs in motion* read a PR's number, state, title and link), and, on the Org, the Repo page
# and a card, each entry's detail block, which only the Inbox's ledger rows show; the Inbox draws no
# facet, so leaves out `completed` instead. An omit, never a list of what to keep: a key the agent
# grows is drawn the day it lands, and only a page that names it loses it.
_RECENT_PR_UNDRAWN = ("head", "base", "branch", "author", "created", "closed", "draft")
REPOS_OMIT_COMMON = ("ledger.recent", *(f"prs.recent.{k}" for k in _RECENT_PR_UNDRAWN))
REPOS_OMIT_PAGE = (*REPOS_OMIT_COMMON, "ledger.entries.detail")
REPOS_OMIT_INBOX = (*REPOS_OMIT_COMMON, "completed")
# …and the Settings page draws each repo's sync verdict and sweep stamp, its open pull requests, its balance and who
# may decide for the person, so leaves out all the rest (§4.5 *The Settings page's own time*, TD-4780)
REPOS_OMIT_SETTINGS = (
    *REPOS_OMIT_PAGE,
    "completed",
    "ledger.entries",
    "ledger.needs",
    "prs.recent",
    "synopses",
    "boards.boards.items",
    "boards.boards.carried",
    "pr_orders",
    "work_orders",
    "seams",
)
# …and what the keepers of the rows and the counts leave out of a `repos` *event*, which only asks them to build or
# recount: each reads the reading afresh then, so the facts, most of a megabyte, would be decoded on the loop for
# nothing, as the build they ask for begins (TD-3463)
REPOS_OMIT_ASK = ("ledger", "completed", "prs", "boards", "synopses")


def forge_rows(repos: Mapping[Any, Any] | None) -> list[tuple[str, str | None, str, str]]:
    """`render.set_forges`' rows from a `repos` reading (§4.10 *A reference is drawn as a link*, TD-2428): one per
    checkout, `(name, origin_path, forge, web)`, so that two that share a name are two and the name is characters.
    Checkouts of one name and origin are one row; an unreadable remote has no origin path and no web."""
    out: dict[tuple[str, str], tuple[str, str | None, str, str]] = {}
    for k, r in (repos or {}).items():
        if isinstance(r, Mapping):
            root = str(r.get("root") or k)
            name = str(r.get("name") or Path(root).name)
            remote = str(r.get("remote") or "")
            path = lb.origin_path(remote)
            out.setdefault((name, path or root), (name, path, reports.forge_of(remote)[0], _https(remote)))
    return list(out.values())


# the reads that do not wait for a settings read that is only due again: those made on a person's press or typing and
# held to a bound on their first byte (a fold's body and the Focus Inbox panel's, under 200 ms, §4.5 *Page loads*,
# TD-3917, and the Queue's find, screen 12 *The read*), and the Inbox page (*The Inbox's own time*, TD-4817),
# the Queue and a card's page (*The card page's own time*, TD-4833)
_NOT_HELD_BY_SETTINGS = re.compile(r"/api/fold|/api/sessions/[^/]+/inbox|/api/queue/find|/inbox|/queue|/card/.+")

# the pages whose route asks `whoami` beside its own reads; every other page has it asked in front (§4.5 *The Sessions
# page's own time*, TD-4743, *The Inbox's own time*, *The card page's own time* and *The Settings page's own time*)
_ASKS_WHOAMI = re.compile(r"/|/inbox|/settings|/repo/[^/]+|/queue|/card/.+")
# of those, the pages whose route asks a due settings read itself, beside its other reads, and waits for it; the
# Inbox's, the Queue's and a card's page's is asked beside the page (`_NOT_HELD_BY_SETTINGS`)
_ASKS_SETTINGS = re.compile(r"/|/repo/[^/]+")


# what a mail entry is drawn with, then what the Settings page reads of a session: the usage chip's hover, the
# **Sweep** card's lines and the director seat's name (§4.5 *The Settings page's own time*, TD-4780)
_KEPT_FIELDS = (
    *("id", "name", "repo", "dir", "team"),
    *("profile", "state", "unattended", "seat", "seat_count", "superseded_by", "builtin", "created"),
)


def mail_records(fleet: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Of each record, what is kept with the rows: what a mail entry is drawn with (its sender's and recipients' names,
    the repo and team its bare references are read by, `queue.record_keys`, and when a reply to it is read, §4.10
    *When it is read*) and what the Settings page reads of it (`_KEPT_FIELDS`)."""
    return [
        {
            **{k: s.get(k) for k in _KEPT_FIELDS},
            "read_when": {"note": (s.get("read_when") or {}).get("note")},
        }
        for s in fleet
    ]


def repos_omit(paths: tuple[str, ...]) -> None:
    """The `repos` reading this request asks for leaves out `paths` (TD-746): a page route says it
    before its first read; a request that says nothing, and a reader with no memo, reads it whole."""
    memo = _REPOS_MEMO.get()
    if memo is not None and memo.get("omit") != paths:
        memo.clear()
        memo["omit"] = paths


class CardRefused(Exception):
    """A read behind `Readings.card` the home refused (§4.7 *`ao card`*, TD-1411): `kind` is `down` (a 503 from any
    read), `no_queue` (the `queue` RPC's refusal) or `refused` (any other read's, the `person` read's among them),
    `why` the host's words."""

    def __init__(self, kind: str, why: str) -> None:
        super().__init__(why)
        self.kind, self.why = kind, why


# what a load's `inbox` answer, or the refusal it met, writes into the waits' reading: None for nothing
WaitsSettle = Callable[[dict[str, Any] | HTTPException], Awaitable[dict[str, Any] | None]]


def repo_named_root(repos: Mapping[str, Any], name: str) -> str | None:
    """The root of the registered repo `name` in a `repos` reading, None where it holds none."""
    return next((str(k) for k, v in repos.items() if isinstance(v, dict) and v.get("name") == name), None)


def horizon_view(
    rows: list[dict[str, Any]], note: str, choices: list[dict[str, str]] | None = None
) -> tuple[dict[str, Any], str]:
    """`Readings.board_view`'s horizon over rows already had, which it does not write into (TD-4774)."""
    h = board_horizon(rows, uiconf.board_show())
    boards = not rows and not note and (board_choices() if choices is None else choices)
    # a moved repo may carry none, and is in the choices for **Make it an entry** alone (§4.4b)
    h["line"] = board_line(h) if rows or any(Path(c["board"]).exists() for c in boards or ()) else None
    return h, note


class Readings:
    """The readings the Inbox is counted from (design §4.4 *Each reading has one owner*, *The Inbox's
    counts*; TD-616): the person inbox, the state rows, the board's horizon and the build chip, each
    over the host agent's RPCs, cached as the page reads them. The UI's `create_app` holds one, and
    `ao inbox --counts` makes its own, so both count with the one `counts_now`."""

    def __init__(self, call: Any = None) -> None:
        self._call = call or agent_call
        self.defs_cache: dict[str, Any] = {"at": 0.0, "org": None}
        self.identity_cache: dict[str, Any] = {"at": 0.0, "info": None}
        self.pull_cache: dict[str, Any] = {"at": float("-inf")}
        self.needs_cache: dict[str, Any] = {"rows": []}
        # whether the last load of `/` had its `inbox` refused under the banner: no *asked you* line is drawn then
        self.asks_refused = False
        self.asks_taken: tuple[tuple[str, ...], ...] | None = None  # the open asks the lines were last made from
        # `began`: when the read of `inbox` the waits are from began, so an older one never replaces them
        self.waits_cache: dict[str, Any] = {"at": 0.0, "waits": None, "began": 0.0}
        self.spend_cache: dict[str, Any] = {"at": 0.0, "teams": None}
        # the rows a page draws, kept (§4.4 *The rows a page draws*, TD-3192): the UI's own; `ao inbox --counts`
        # and `ao card`'s in-process road keep none, and derive as a request did before
        self.rows: RowsKeeper | None = None
        # each repo's board rows as the rows' build last derived them, by root, with what they were read from
        # (`board_reading`'s `kept`, TD-3217): a build derives again only the repos whose reading moved
        self.board_kept: dict[str, Any] = {}
        # each repo's kept part of the Repo page's lists, by root, with the reading's `n` it was derived from
        # (`repo.lists_reading`, TD-3244): a build derives again only the repos whose reading moved
        self.lists_kept: dict[str, Any] = {}
        # the ledger's rows that wait on the person as the build last derived them, each repo's by root, with what they
        # were read from, and what reads every repo's ledger and boards (`ledger_for_you`'s `kept`, TD-3245)
        self.for_you_kept: dict[str, Any] = {}
        # whether any page's stream says it is visible (`CountsKeeper.watching`): the build reads the person inbox
        # with `watching` then, which the home keeps as Looking (§4.10 *When: once, after a minute*, TD-3262)
        self.watching: Callable[[], bool] = lambda: False

    async def call(self, method: str, **params: Any) -> Any:
        """One host-agent RPC of this reader's. The reads a rows' build makes together (`_ask_together`) answer here
        with what they got; each other call of a build's adds up its wait (`timing.Work`), which with theirs makes the
        time it waited, and the rest its own work (§4.4 *What a build costs*, TD-3411, TD-4156)."""
        if (asked := _ASKED.get()) and (got := asked.get(_asked_key(method, params))) is not None:
            ok, value = got
            if not ok:
                raise value
            return value
        work = timing.work_now()
        if work is None:
            return await self._call(method, **params)
        t0 = time.perf_counter()
        try:
            return await timing.Stepped(self._call(method, **params), work.decoded)
        finally:
            took = (time.perf_counter() - t0) * 1000
            work.waited += took
            work.reads[method] = work.reads.get(method, 0.0) + took

    async def kept(self) -> dict[str, Any] | None:
        """The kept rows (`RowsKeeper.get`), made from readings at or past the counts this request names
        (`_ROWS_AT`), or None where this process keeps none or inside the build itself — the read then derives, as
        before. Before a first build that has not come within its wait it is `_rows_loading()`: the page is drawn as
        still loading, never a list's empty state (TD-3217). While builds fail with none kept (`RowsKeeper.failing`,
        the reason logged) it is None too: the request derives, and draws what that meets, never *still loading*."""
        if self.rows is None or _DERIVING.get():
            return None
        press = _ROWS_PRESS.get()
        got = await self.rows.get(at=_ROWS_AT.get(), wait=self._wait_left(), press=press)
        self._say_after(press)
        if got is None:
            loading = rows_mod.KEEP and not self.rows.failing and not _ROWS_DERIVE.get()
            return _rows_loading() if loading else None
        return got

    def _wait_left(self) -> float | None:
        """What is left of the request's one bound on waiting for the kept rows, set by its first wait; None for a
        read of its own (`rows.WAIT`)."""
        if (box := _ROWS_DEADLINE.get()) is None:
            return None
        return max(0.0, box.setdefault("at", time.monotonic() + rows_mod.WAIT) - time.monotonic())

    def _say_after(self, press: int) -> None:
        """`X-Rows-After`: whether the rows read were built after the press the request sends."""
        if press and self.rows is not None and (box := _ROWS_DEADLINE.get()) is not None:
            box["after"] = self.rows.after(press)

    async def pair(self) -> rows_mod.Pair | None:
        """The kept pair a Queue or card page draws (§4.5 screen 12 *The Queue's own time* item 2, TD-4704): the
        keeper's `queue` reading with the rows kept beside it, waiting only for counts or a press serial this request
        names. None where this process keeps no rows."""
        if self.rows is None:
            return None
        press = _ROWS_PRESS.get()
        got = await self.rows.pair(at=_ROWS_AT.get(), wait=self._wait_left(), press=press)
        self._say_after(press)
        return got

    async def found(self) -> tuple[cardfind.Index | None, bool]:
        """The find's index of the kept rows (§4.5 screen 12 *The read*, TD-3942), made by this ask where they have none
        (TD-4157), and whether the rows are still to be read: `(None, True)` before a first build that has not come
        within its wait; `(None, False)` where the ask derives — no keeper, builds failing with none kept, a reading
        with no `queue`, or an index that could not be made. While a press holds a row out it waits for a build begun
        after that press, so the row is not found again."""
        if self.rows is None or not rows_mod.KEEP:
            return None, False
        press = self.rows.presses if self.rows.held() else _ROWS_PRESS.get()
        got, kept = await self.rows.found(at=_ROWS_AT.get(), press=press)
        return got, not kept and not self.rows.failing

    async def mine(self) -> dict[str, Any] | None:
        """The person's view of the kept rows (`kept`'s `people`, by the person's name), `_rows_loading()`'s view
        before a first build, or None where the read derives. The rows a press holds out (`RowsKeeper.held`,
        TD-3262) are dropped from its sections and its Inbox part, before any number is counted from them."""
        kept = await self.kept()
        if kept is None:
            return None
        mine = (kept.get("people") or {}).get(PERSON) or _rows_loading()["people"][PERSON]
        held = self.rows.held() if self.rows is not None else frozenset()
        return {**self._held_out(mine, held), "choices": kept.get("choices")}

    def _held_out(self, mine: Mapping[str, Any], held: Collection[tuple[str, ...]]) -> dict[str, Any]:
        """The person's view less the rows presses hold out, in new dicts and lists: nothing is written into `mine`,
        which may be the kept reading itself."""
        if not held or "inbox" not in mine:
            return dict(mine)
        sections = sections_held(mine["sections"], held, datetime.now(UTC))
        part = mine["inbox"]
        got = dict(part["got"])
        for k in ("entries", "trail", "handed"):
            if isinstance(got.get(k), list):
                got[k] = drop_held(got[k], held)
        rail = rail_rows(sections, part["hz"]["ahead"], ledger_rows(part["lf"]))
        states = drop_held(part["states"], held)
        return {**mine, "sections": sections, "inbox": {**part, "got": got, "states": states, "rail": rail}}

    async def shared(self) -> dict[str, Any] | None:
        """`mine`, **not copied**, for a reader that writes nothing into it (§4.5 *The Inbox's own time*, TD-4769):
        the kept pair's reading whether or not the pair stands, the held rows dropped into new lists. Where no pair is
        kept it is `mine`: waited for, still loading, or None where the read derives."""
        if self.rows is None or _DERIVING.get() or (pair := await self.pair()) is None:
            return await self.mine()
        mine = (pair.got.get("people") or {}).get(PERSON) or _rows_loading()["people"][PERSON]
        of = rows_mod.Stamp(pair.inbox_rev, pair.at)  # what the kept boxes are taken by (TD-4820)
        view = self._held_out(mine, pair.held)
        return {**view, "choices": pair.got.get("choices"), "of": of, "held": bool(pair.held)}

    async def boxes(self, kept: Mapping[str, Any], origin: str, whole: Collection[str]) -> inbox_boxes.Boxes | None:
        """The Inbox's kept boxes for the reading `inbox_kept` gave (§4.5 *The Inbox's own time*, TD-4820), made
        where none stand; None where the request draws its own (`RowsKeeper.boxes`)."""
        if self.rows is None:
            return None
        own = bool(whole) or kept["held"] or kept["down"] is not None
        return await self.rows.boxes(kept["of"], origin, own=own)

    async def looking(self) -> None:
        """The person inbox's read with `watching`, its answer set aside (§4.10 *Looking*, TD-3262): what a visible
        page's poll, and a page that becomes the first visible one, tell the home without deriving a row."""
        with contextlib.suppress(Exception):  # display only: the home hears Looking at the next build or poll
            await self.call("inbox", id=PERSON, watching=True)

    async def look_kept(self) -> None:
        """`looking`, where the counts are counted from the kept rows; elsewhere the count's own read carries it."""
        if self.rows is not None and rows_mod.KEEP:
            await self.looking()

    async def inbox_kept(self) -> dict[str, Any] | None:
        """The Inbox part of the kept rows (§4.5 *The Inbox's own time* item 2, TD-3262), as the Inbox page, its poll,
        its counts and the message page read it: the person inbox as drawn (`got`), the state rows, the sections, the
        board horizon and its note, *Later*'s ledger rows, the rail's rows and whether `director:` is defined, the
        holds applied, the boards a row may be put on (`choices`, as the build made them, TD-4817), and `down`, when
        the keeper last found the host agent not answering. **Shared with the keeper and never to be written**
        (`shared`, TD-4769). Read as the step `rows`; None where the request derives — no keeper, a build still to come
        past its wait, builds failing with none kept — as TD-3217 has it for the rows already."""
        with timing.step("rows"):
            mine = await self.shared()
        if mine is None or "inbox" not in mine:
            return None
        down = self.rows.down if self.rows else None
        taken = {"of": mine.get("of"), "held": mine.get("held", False)}  # with the rows, in one step (TD-4820)
        return {**mine["inbox"], **taken, "sections": mine["sections"], "choices": mine["choices"], "down": down}

    async def kept_sections(self) -> dict[str, Any] | None:
        """The Inbox's sections from the kept rows, as a load of the Sessions page counts them (§4.5 *The Sessions
        page's own time* item 1, TD-4743): the kept pair's, the held rows dropped into new lists, nothing copied or
        written. Waits only for what this request names (its press, its counts). None where no rows are kept."""
        if self.rows is None or not rows_mod.KEEP or (pair := await self.pair()) is None:
            return None
        mine = (pair.got.get("people") or {}).get(PERSON)
        return self._held_out(mine, pair.held)["sections"] if mine and "inbox" in mine else None

    def asked_rows(self) -> list[dict[str, Any]]:
        """The *Needs you* rows the *asked you* lines are made from (§4.5a *team card: Answer needed / Doing*): the
        kept rows', in place and in one step with no await, else `needs_cache`'s; none while the last load of `/` had
        its `inbox` refused under the banner (TD-4743)."""
        if self.asks_refused:
            return []
        if self.rows is not None and rows_mod.KEEP and (got := self.rows.kept_now()) is not None:
            mine = (got[0].get("people") or {}).get(PERSON)
            if mine and "inbox" in mine:
                return self._held_out(mine, got[1])["sections"]["needs"]
        return self.needs_cache["rows"]

    def tell_asks(self) -> None:
        """Mark every live run's groups where the open asks the *asked you* lines are made from differ from those
        last taken (§4.5 *The Sessions page's own time*, TD-4743): called as the kept rows move, a press's hold begins
        or ends, and a load changes the refused mark. No card is redrawn."""
        asks = tuple(
            tuple(str(e.get(k) or "") for k in ("id", "from", "at", "text")) for e in open_asks(self.asked_rows())
        )
        if asks != self.asks_taken:
            self.asks_taken = asks
            tell_runs(set())

    async def rows_build(self) -> dict[str, Any]:
        """The rows' one build (TD-3192, TD-3217), its eleven reads asked together (`_ask_together`): the `repos`
        reading once, without the parts no row of it reads (`REPOS_OMIT_INBOX`, TD-3410), the records, the person inbox
        and the `queue` reading, then what is true for everyone — every repo's board rows, derived again only for the
        repos whose reading moved — and a person's view of it by name: the ledger's rows that wait on them, each repo's
        derived again only where its reading or what it reads beside it moved (TD-3245), and the cards' mail, derived
        whole. Each derivation runs off the loop. It answers the counts it was made from and whether its `queue` reading
        is under its repo readings (`rows.made_from`), how long it waited for the host agent's answers (`read_ms`) and
        each repo reading's `n` (`repos_n`), from which the keeper says how many moved (TD-3411). It hands the keeper
        its `queue` reading, from which the find's index is made after the rows are kept, never in the build (TD-4157).
        Run by the keeper in a context of its own, never a request's.

        The build is one reading (`reading.one_reading`, TD-3372): a file it reads for every row it derives — this
        host's entry, a checkout's board path, the profiles and logins — is read once per build, and a scan its rows
        share is an index made on its first ask and gone with the build (`reading.once_of`, TD-3410)."""
        work = timing.work_begin()
        with reading_mod.one_reading():
            made = await timing.Stepped(self._rows_build(), work.spent)
        # what the build itself ran, told from what it waited for (TD-3463): its line's `cpu_ms`, `gc_ms` and `parts`
        return {
            **made,
            "read_ms": work.waited,
            "work": {"cpu_ms": work.cpu - work.read, "gc_ms": work.gc, "parts": work.parts, "reads": work.reads},
        }

    async def _ask_together(self) -> dict[tuple[str, str], tuple[bool, Any]]:
        """A build's eleven reads, asked at once (§4.4 *A build's reads are made together*, TD-4156): each answer, or
        the failure it met, by `_asked_key`, for `call` to give where the derivation asks for it. It returns once every
        read has ended, a cancelled build's too."""
        work = timing.work_now()
        asks: list[tuple[str, dict[str, Any]]] = [
            ("settings", {}),
            ("list", {}),
            ("queue", {}),  # whole: the find's index reads each completed line's words
            # with `watching` while a page is visible: the home hears Looking from the build (TD-3262)
            ("inbox", {"id": PERSON, **({"watching": True} if self.watching() else {})}),
            ("repos", {"omit": list(REPOS_OMIT_INBOX)}),  # what no row of it reads stays at the home (TD-3410)
            ("ops", {"failed": True}),
            ("host", {}),
            # no row is made of these four: they are kept for the Queue and a card's page (`_KEPT_ANSWERS`, TD-4893)
            ("usage", {}),
            ("gate", {}),
            ("whoami", {}),
            ("intake", {}),
        ]

        async def ask(method: str, params: dict[str, Any]) -> tuple[bool, Any]:
            t0 = time.perf_counter()
            try:
                return True, await self._call(method, **params)
            except Exception as e:  # noqa: BLE001 — raised where the derivation asks for it, which says what it means
                return False, e
            finally:
                if work is not None:
                    work.reads[method] = work.reads.get(method, 0.0) + (time.perf_counter() - t0) * 1000

        t0 = time.perf_counter()
        try:
            # a group, not `gather`, which ends a cancel at the first read to end and leaves the others closing
            async with asyncio.TaskGroup() as group:
                tasks = [group.create_task(ask(m, p)) for m, p in asks]
        finally:
            if work is not None:
                work.waited += (time.perf_counter() - t0) * 1000
        return {_asked_key(m, p): g for (m, p), g in zip(asks, (t.result() for t in tasks), strict=True)}

    async def _rows_build(self) -> dict[str, Any]:
        asked = await self._ask_together()
        answers = {m: got for (m, _), (ok, got) in asked.items() if ok and m in _KEPT_ANSWERS}
        token = _ASKED.set(asked)
        try:
            return {**await self._rows_derive(), "answers": answers}
        finally:
            asked.clear()  # a task the build left behind asks for itself
            _ASKED.reset(token)

    async def _rows_derive(self) -> dict[str, Any]:
        _DERIVING.set(True)
        _REPOS_MEMO.set({"omit": REPOS_OMIT_INBOX})  # what no row of it reads stays at the home (TD-3410)
        _BUILT.set({})
        with contextlib.suppress(Exception):  # display settings: a failed read keeps the last
            uiconf.set_read(await self.call("settings"))
        # the boards a row may be put on, made once, off the loop, before anything here asks for them (they are read
        # once a reading, TD-3372); the Inbox and its message page draw them from what is kept (TD-4817)
        with timing.part("board"):
            choices = await timing.off(board_choices)
        fleet = await self.call("list")
        queue: dict[str, Any] | None = None
        with contextlib.suppress(Exception):  # an older home, a node's link down: no card holds a row
            queue = await self.call("queue")  # whole: the find's index reads each completed line's words
        # with `watching` while a page is visible: the home hears Looking from the build (TD-3262)
        with timing.part("inbox"):
            inbox = await self.person_inbox(fleet, watching=self.watching(), choices=choices)
        with timing.part("board"):
            board = await self.board_all()
        if board[1].startswith("board items are not shown"):  # the reading could not be had: no build
            raise RuntimeError(board[1])
        repos = await self.repos()  # the reading the board was derived from, read once (`_REPOS_MEMO`)
        off = await timing.off(teamstore.first_shape_off)
        # the Repo page's lists, the part that reads each repo's reading alone (TD-3244): its pass is the page's
        with timing.part("lists"):
            lists = await timing.off(lists_reading, repos, self.lists_kept, off)
        everyone = {"board": board, "lists": lists, "choices": choices}
        # one person today (§4.5c *Teams of people*)
        people = {PERSON: await self.person_rows(fleet, inbox, queue, choices)}
        counts, whole = rows_mod.made_from(
            repos, inbox.get("rev"), (queue or {}).get("counts") if isinstance(queue, dict) else None
        )
        repos_n = {str(root): v.get("n") for root, v in (repos or {}).items() if isinstance(v, dict)}
        made = {"counts": counts, "whole": whole, "repos_n": repos_n, "roots": await self.repo_roots(), "queue": queue}
        made["records"], made["fleet"] = mail_records(fleet), fleet
        return {**everyone, "people": people, **made}

    async def person_rows(
        self,
        fleet: list[dict[str, Any]],
        inbox: dict[str, Any],
        queue: dict[str, Any] | None,
        choices: list[dict[str, str]],
    ) -> dict[str, Any]:
        """A person's view of the rows (§4.4 *The rows a page draws*, TD-3217): a pass over what is true for
        everyone by the person's name — the ledger's rows that wait on them and each Queue card's mail (`card_mail`'s
        sections and *Later*), over the build's `queue` reading — and the Inbox's own part (TD-3262): the person
        inbox as drawn, the state rows, the board horizon and *Later*'s ledger rows after the cards took theirs, the
        rail's rows and whether `director:` is defined; the sections are the one derivation both draw from."""
        with timing.part("ledger"):
            ledger = await self.ledger_view(fleet, inbox["entries"], inbox.get("handed") or (), inbox.get("rev"))
        _BUILT.get()["ledger"] = ledger  # type: ignore[index]
        part = await inbox_reading(self, fleet, card_index(queue or {}), choices, inbox=inbox)
        return {"ledger": ledger, "sections": part.pop("sections"), "later": part.pop("later"), "inbox": part}

    async def queue_cards(self) -> dict[str, tuple[str, str]]:
        """The open Queue cards' entries (`ui.queue.card_index`), which say where an Inbox row is drawn
        (§4.5 screen 6 *Where a row is drawn*, TD-771): empty from a home that serves no Queue, so every
        row is the Inbox's, as before it."""
        try:
            # the completed cards' ids alone: an item that needs the person draws on its kept card (TD-1468)
            got = await self.call("queue", omit=["completed.entries", "completed.titles"])
        except Exception:  # an older home, a node's link down: the Inbox draws everything
            return {}
        wait_for_queue(got)  # the kept rows read after it are at or past it (TD-3217)
        with timing.step("cards"):  # the card index, after its `rpc_queue` (§4.5 *The Inbox's own time*, TD-3261)
            return card_index(got)

    async def defs(self) -> orgmod.Org:
        """The team definitions, read at most once in `DEFS_TTL` seconds: the events stream
        re-renders every header on every delta — a definition edited by hand shows within that."""
        c = self.defs_cache

        async def read() -> None:
            # off the loop: every open page shares it, and the read is a file per registered repo; its age
            # from when it was had, so a read slower than the TTL is not due again at once (TD-2500)
            c.update(org=(await asyncio.to_thread(org_here))[0], at=time.monotonic())

        due = c["org"] is None or time.monotonic() - c["at"] > DEFS_TTL
        # the events run draws from the last, and every card again once a read moves it (TD-2500)
        await refresh(c, due, c["org"] is not None, read, value=lambda: c["org"], moved=lambda _b, _a: None)
        return c["org"]

    async def seats_of(self, fleet: list[dict[str, Any]]) -> dict[str, str]:
        """The ids in `fleet` a team definition names as a seat — what `view()` draws *on call*
        while nobody is in one (TD-097). Every page that draws a pill asks, so they agree."""
        return teamrun.seat_ids(await self.defs(), fleet)

    async def repos(self) -> Any:
        """The `repos` reading, once per request (`_REPOS_MEMO`, TD-739), without what the request's
        page leaves out (`repos_omit`, TD-746)."""
        memo = _REPOS_MEMO.get()
        if memo is not None and "got" in memo and time.monotonic() - memo["at"] <= REPOS_MEMO_TTL:
            return memo["got"]
        omit = (memo or {}).get("omit")
        got = await (self.call("repos", omit=list(omit)) if omit else self.call("repos"))
        if isinstance(got, Mapping):
            entryid.learn(got)  # each repo's prefixes, which the page's readers of prose take (§4.4)
        if memo is not None:
            memo.update(got=got, at=time.monotonic())
        return got

    async def repo_roots(self) -> dict[str, str]:
        """`{name: root}` of the `repos` reading (`queue.repo_roots`), so a question's bare `TD-n` is linked by its
        asker's repo as the Queue's reading names it (TD-1509); `{}` when the reading cannot be had. Where the rows
        are kept, the last build's (§4.5 *Page loads*, TD-3917): no request waits on the `repos` RPC for it, and the
        build set the forge table. The kept reading is peeked, never waited for or copied."""
        kept = self.rows.peek() if self.rows is not None and rows_mod.KEEP and not _DERIVING.get() else None
        if roots := (kept or {}).get("roots"):
            return dict(roots)
        try:
            repos = await self.repos()
            roots = repo_roots(repos)
            rows = forge_rows(repos) if roots else None
        except Exception:  # an older home, a node's link down: a repo is named by its directory
            return {}
        if rows is not None:  # a read that fails leaves the forge table as it was (§4.10, TD-2428)
            rendermod.set_forges(rows)
        return roots

    def kept_records(self) -> list[dict[str, Any]] | None:
        """The last build's records (`mail_records`), shared and never to be written; None where none are kept."""
        return self.rows.records() if self.rows is not None and rows_mod.KEEP else None

    async def mail_records(self) -> list[dict[str, Any]]:
        """The records a mail fold and the Focus Inbox panel draw an entry with (`mail_records`): where the rows are
        kept, the last build's, so neither read asks `list`, every record there is (§4.5 *Page loads*, TD-3962);
        where none is kept, `list`'s."""
        kept = self.kept_records()
        return kept if kept is not None else await self.call("list")

    async def repo_facts(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """The home's repo facts and doing log (§4.4 *Repo facts*, TD-176), each `{}` when the agent
        cannot give it — an older agent, a node whose link is down: the facets then read *no repo
        here* and an empty feed rather than taking the page down."""
        repos: dict[str, Any] = {}
        doing: dict[str, Any] = {}
        with contextlib.suppress(Exception):
            repos = await self.repos()
        with contextlib.suppress(Exception):
            doing = await self.call("doing_log")
        return repos, doing

    async def identity_info(self) -> dict[str, Any]:
        """This host's identity mode (design §4.8a), for the Org's one-line note. The `identity`
        RPC is a never-gated read, and it is read at most once every `DEFS_TTL` seconds — the same
        idiom as the team definitions, so a page under a delta storm never asks per render. An
        agent that is down or too old to answer leaves the note off rather than the page."""
        now = time.monotonic()
        if self.identity_cache["info"] is None or now - self.identity_cache["at"] > DEFS_TTL:
            try:
                self.identity_cache.update(at=now, info=await self.call("identity"))
            except HTTPException as e:
                if e.status_code != 503:  # down is no answer: a load asks it beside the reads that say so
                    self.identity_cache.update(at=now, info={})
        return self.identity_cache["info"] or {}

    async def team_spend(self) -> dict[str, Any]:
        """Today's `seats` row by team, for each team card's **spend** figure (§4.5a *team card: spend*,
        TD-832): read at most once in `SPEND_TTL` seconds, since every delta re-renders the headers and
        a day's figure moves by the turn. An agent that is down or too old leaves the figures off."""
        c = self.spend_cache

        async def read() -> None:
            got: dict[str, Any] = {}
            try:
                got = {str(t.get("team")): t for t in (await self.call("seats", window="day")).get("teams") or []}
            except HTTPException as e:
                if e.status_code == 503:  # down is no answer: a load asks it beside the reads that say so
                    return
                log.debug("the seats read was refused; the spend figures are left off", exc_info=True)
            except Exception:  # noqa: BLE001 — an agent too old: the figures are left off, never the page
                log.debug("the seats read failed; the spend figures are left off", exc_info=True)
            c.update(teams=got, at=time.monotonic())

        due = c["teams"] is None or time.monotonic() - c["at"] > SPEND_TTL
        # the events run draws from the last, and the headers again once a read moves it (TD-2500)
        await refresh(c, due, c["teams"] is not None, read, value=lambda: c["teams"])
        return c["teams"] or {}

    async def pull_marks(self) -> None:
        """The home's pull readings (`host`'s `pulls`, §6 *Pull*) into `inbox.PULLS`, which the
        *behind* origin note's tail reads (TD-263); at most once in `DEFS_TTL`.
        An agent that cannot give them — an older one, a node — leaves the note without a tail."""
        now = time.monotonic()
        if now - self.pull_cache["at"] <= DEFS_TTL:
            return
        self.pull_cache["at"] = now
        got: dict[str, Any] = {}
        with contextlib.suppress(Exception):
            got = dict((await self.call("host")).get("pulls") or {})
        refill(inbox_mod.PULLS, got)

    @timing.timed("board")
    async def board_all(self) -> tuple[list[dict[str, Any]], str]:
        """Every open board row of this host's repos and the note beside them (TD-069 step 3), from the
        host agent's `boards` reading on the `repos` RPC (§4.4 *Each reading has one owner*, *The
        boards*, TD-615): the page runs no reader, and a press's write-back is in the reading before its
        RPC answers. Every open row, the ones not yet due too, for the board's horizon (TD-220). On a
        node the org is the home's (§4.4a), so a node draws none; an agent that cannot answer is said."""
        if hosts.is_node():
            return [], ""
        if (kept := await self.kept()) is not None:  # read, never derived (TD-3192)
            rows, note = kept["board"]
            return rows, note
        if (built := _BUILT.get()) is not None and "board" in built:  # the build's own, derived once (TD-3217)
            return built["board"]
        await self.pull_marks()
        try:
            repos = await self.repos()
        except Exception as e:  # noqa: BLE001 — said in words, never an empty board
            return [], f"board items are not shown: the host agent's repo reading could not be read ({e})"
        org, host = await self.defs(), host_name()
        # reads the marker per checkout (§4.9e); a switched team's rows narrow to it (§4.9d, TD-2584)
        boards_of = await timing.off(repo_boards, org, host, uiconf.switched_teams())
        fleet: list[dict[str, Any]] = []
        if await timing.off(teamstore.first_shape_off):  # a Doer then resolves to a built-in tech lead (§4.9e)
            with contextlib.suppress(Exception):  # no list: a doer reads as unresolved, drawn by the lane test
                fleet = await self.call("list")
        hands = doer_hands(org, host, declared_of(repos), fleet)
        # off the loop (TD-670): every repo's board rows and their standings run to ~40 ms on the live
        # home, on every recount of the Inbox's counts as on the page's read; the build's derives again only the
        # repos whose reading moved, while what every repo's rows read beside it holds (TD-3217)
        repos = repos if isinstance(repos, dict) else {}
        if built is None:
            rows, note = await timing.off(board_reading, repos, boards_of, hands)
            opsmod.lay(rows, await self.failed_ops())  # each row's signature, and a failed press's line (TD-3193)
            return rows, note
        # what a doer's resolution reads (`doer_target`): the teams' repos and checkouts, and of the records the
        # built-in tech leads' seats alone — never a session's state, which moves on every turn
        seats = [
            (f.get("id"), f.get("name"), f.get("team"), f.get("repo"), f.get("superseded_by"))
            for f in fleet
            if f.get("builtin") == "techlead"
        ]
        beside = json.dumps(
            [
                boards_of,
                declared_of(repos),
                host,
                sorted((n, t.repo) for n, t in org.teams.items()),
                org.checkouts,
                sorted(seats, key=str),
            ],
            sort_keys=True,
            default=str,
        )
        rows, note = await timing.off(board_reading, repos, boards_of, hands, self.board_kept, beside)
        rows = [dict(r) if isinstance(r, dict) else r for r in rows]  # the lay below never writes the repos' kept rows
        opsmod.lay(rows, await self.failed_ops())  # each row's signature, and a failed press's line (TD-3193)
        built["board"] = (rows, note)
        return rows, note

    async def failed_ops(self) -> list[dict[str, Any]]:
        """The failed operations of a page's press the home holds (§4.4 *A press is an operation*, TD-3193), which the
        rows lay over their items' rows; none where the home cannot say (an older home, the agent down)."""
        try:
            got = await self.call("ops", failed=True)
        except Exception:  # noqa: BLE001 — no line is drawn rather than no rows
            return []
        return [o for o in (got or {}).get("ops") or () if isinstance(o, dict)]

    async def board_items(self) -> tuple[list[dict[str, Any]], str]:
        """The Inbox's **due** board rows and the note beside them: what is counted is what is due,
        under every mode (TD-220)."""
        rows, note = await self.board_all()
        # a line hidden by its `Hide until:` is the Snoozed fold's alone, never counted (TD-1349)
        return [r for r in rows if r.get("due_now", True) and not r.get("hidden")], note

    async def board_view(
        self, choices: list[dict[str, str]] | None = None, rows: tuple[list[dict[str, Any]], str] | None = None
    ) -> tuple[dict[str, Any], str]:
        """The board's horizon (§4.5 screen 6, TD-220) over every open row, sorted by the person's
        `inbox.board_show`, and the note: `due` is `board_items`' rows, `ahead` *Board, coming up*,
        `hidden` the *not shown* fold, and `line` the words that say the mode — None when no board
        was read (a reading that failed says so in its note instead). `choices` the request's own
        `board_choices()`, read once by a route that passes it (§4.5 *Page loads*, TD-879)."""
        return horizon_view(*(rows if rows is not None else await self.board_all()), choices)

    @timing.timed("inbox")
    async def person_states(self, fleet: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The session-state rows of the Inbox (design §4.5 screen 6, TD-069 step 2), from the
        fleet the request already read. Every host the home knows, exactly as the Org shows them —
        the same records and the same `view()` — plus this host's own identity alarms (§4.8a).

        Rendered server-side on the page's load *and* on its poll: a state that changed between
        polls is corrected by the next one, and nothing here has to ride the pushed stream to be
        no more than a few seconds behind the Org."""
        icons = await role_icons(fleet)
        seats = await self.seats_of(fleet)
        # what each waits on (§4.2 *Waiting*, TD-428), so a row's pill is the Org card's
        waits, repos = await self.person_waits(), {}
        with contextlib.suppress(Exception):  # an older agent, a node's link down: no marks, no PR rows
            repos = await self.repos()
        # every record's view off the loop (TD-670): ~2 ms a record with the live home's repo readings,
        # on every recount of the Inbox's counts as on the page's read
        views = await timing.off(
            lambda: [view(s, fleet, icons=icons, seats=seats, repos=repos, waits=waits) for s in fleet]
        )
        info = await self.identity_info()
        rows = state_rows(
            views,
            host_alarms=alarm_view(info.get("alarms")),
            host=str(info.get("host") or host_name()),
            identity_mode=str(info.get("mode") or ""),
        )
        # §4.5a *Inbox row: promote* (TD-132 slice 3): the home's readings; a node has none
        home = await self.call("host")
        return (
            rows
            + promote_rows(home.get("promotes"))
            # §4.5a *Inbox row: red PR* (TD-613): a repo no team services, from the repo readings
            + red_pr_rows(repos, fleet, cut_over=await timing.off(teamstore.first_shape_off))
            # §4.5a *Inbox row: a notice* (TD-3599): what a job or an audit's record holds for the person
            + notice_rows(repos)
            # §4.5a *Inbox row: fork's PR* (TD-1292): ready to precheck, in any repo; the line's host the home's
            + fork_pr_rows(repos, fleet, str(home.get("home") or hosts.home_name()))
            # §4.5a *Inbox row: another login's PR* (TD-3151): not handed over, in any repo
            + login_pr_rows(repos, fleet, str(home.get("home") or hosts.home_name()))
            # §4.5a *Inbox row: CI not starting* (TD-687): the home's spells, Open's billing page off the loop
            + await timing.off(ci_not_run_kinds, ci_not_run_rows(home.get("ci_spells")))
            # §4.5a *Inbox row: temporary space low* (TD-2083): the home's spells, a row per host and pool
            + disk_low_rows(home.get("disk_low"))
            # §4.5a *Inbox row: preferences proposed* (§4.9b, TD-663): the home's groom state
            + prefs_rows(home.get("prefs"))
            # §4.5a *Inbox row: memory low* (TD-2136): the home's spells, a row per host and half
            + memory_low_rows(home.get("memory_low"))
            # §4.5a *Inbox row: processes left behind* (TD-2137): the home's spells, a row per host
            + left_behind_rows(home.get("left_behind"))
            # §4.5a *Inbox row: waiting for room* (TD-2887): the home's waits, a row per host 15 minutes on
            + room_wait_rows(home.get("room_waits"))
            # §4.5a *Inbox row: sessions killed* (TD-2820): the home's incidents, a row each, lines read off the views
            + killed_rows(home.get("killed"), views)
            # §4.5a *Queue card / Inbox: stuck row* (§6 rule 13, TD-1497): the home's stuck asks, Open where held
            + stuck_rows(home.get("stuck"), records=fleet)
        )

    @overload
    async def person_waits(self) -> dict[str, Any]: ...

    @overload
    async def person_waits(
        self, fresh: Literal[True], settle: WaitsSettle
    ) -> tuple[dict[str, Any], dict[str, Any] | HTTPException]: ...

    async def person_waits(self, fresh: bool = False, settle: WaitsSettle | None = None) -> Any:
        """What each session waits on, from the person inbox (`waits_of`, §4.5a **waiting** mark,
        TD-274), for the surfaces that do not read the inbox themselves — the events stream, Focus,
        the sessions list — read at most once in `DEFS_TTL` seconds; `{}` when
        the inbox cannot be read (a node's link down), and no card then says it waits.

        `fresh` is a load of the Sessions page's own read (§4.5 *The Sessions page's own time*, TD-4743), as
        `home_reading`'s: it answers the waits now held beside the `inbox` answer whole, or the `HTTPException` it
        met. `settle` says what that answer writes into the reading, None for nothing. Either way an answer whose
        read began before the held one's is set aside."""
        c = self.waits_cache

        def moved(was: dict[str, Any], now: dict[str, Any]) -> set[str]:  # the records whose waits moved
            return {i for i in {*was, *now} if was.get(i) != now.get(i)}

        def put(waits: dict[str, Any], began: float) -> bool:
            if began < c["began"]:
                return False
            c.update(waits=waits, at=time.monotonic(), began=began)
            return True

        began = time.monotonic()
        if fresh:
            assert settle is not None
            try:
                answer: dict[str, Any] | HTTPException = dict(await self.call("inbox", id=PERSON))
            except HTTPException as e:
                answer = e
            waits = await settle(answer)
            before = c["waits"]
            if waits is not None and put(waits, began) and before is not None and waits != before:
                tell_runs(moved(before, waits))
            return (c["waits"] or {}), answer

        async def read() -> None:
            began = time.monotonic()
            got: dict[str, Any] = {}
            with contextlib.suppress(Exception):
                got = dict(await self.call("inbox", id=PERSON))
            put(waits_of(got.get("entries") or []), began)

        due = c["waits"] is None or time.monotonic() - c["at"] > DEFS_TTL
        # the events run draws from the last, and redraws a record once a read moves its waits (TD-2500)
        await refresh(c, due, c["waits"] is not None, read, value=lambda: c["waits"], moved=moved)
        return c["waits"] or {}

    @timing.timed("inbox")
    async def person_inbox(  # noqa: C901 — TD-3732
        self, fleet: list[dict[str, Any]], watching: bool = False, choices: list[dict[str, str]] | None = None
    ) -> dict[str, Any]:
        """The person inbox as every surface here reads it (§4.10, §4.5a): the `inbox` RPC with no
        caller and no id — **a person's read, which sets no `read_at`**, because a person is not
        the session. That is what lets the Inbox page poll it every few seconds without marking
        anything read and without freeing a depth slot an unanswered question still holds; it is
        the rule the dialog this page replaces already relied on, so no `peek` was needed. Each
        sender gets the name it is known by, and `from_open` the id **Open** goes to while that
        record still exists (§4.5 screen 6: a row opens the session that needs the person).
        `watching`: the read is from a visible page, which the home keeps (§4.10 *Looking*, TD-319)."""
        # names `person` (TD-634): no caller's own inbox ever stands in for it — a caller the host reads
        # as a session is refused the person's, and marks nothing
        got = await (self.call("inbox", id=PERSON, watching=True) if watching else self.call("inbox", id=PERSON))
        # written into below, on copies: a build's answer is read by others as it came (TD-4156)
        got = {
            **got,
            **{k: [dict(e) if isinstance(e, dict) else e for e in got[k]] for k in ("entries", "trail") if got.get(k)},
        }
        names = {o.get("id"): o.get("name") or o.get("id") for o in fleet}
        records = {o.get("id"): o for o in fleet}
        # §4.5a *Inbox row: FYI* → **Put on the board** (TD-140): the form's board is the sender's
        # repo's, when this host knows that repo and it carries one; else the person picks
        offered = board_choices() if choices is None else choices
        boards_of = {c["root"]: c["board"] for c in offered}
        moved_boards = {c["board"] for c in offered if c.get("moved")}
        all_moved = bool(offered) and len(moved_boards) == len(offered)

        def board_of(sid: Any) -> str:
            repo = str((records.get(sid) or {}).get("repo") or "")
            return boards_of.get(str(Path(repo).expanduser().resolve()), "") if repo else ""

        def board_default(row: dict[str, Any], sid: Any) -> None:
            row["board_default"] = board_of(sid)
            # **Make it an entry** (§4.4b): the row's repo has moved, or every repo the form could pick has
            row["board_moved"] = row["board_default"] in moved_boards if row["board_default"] else all_moved

        for t in got.get("trail") or ():
            if isinstance(t, dict):
                board_default(t, t.get("sid"))
        at = datetime.now(UTC)
        here = host_name()
        handed_by = {str(h.get("id")): h for h in got.get("handed") or () if isinstance(h, dict) and h.get("id")}
        lift_repos: dict[str, Any] | None = None  # the repo readings a lifting ask's `go_builds` reads, once
        for e in got["entries"]:
            e["from_name"] = "person" if e["from"] == "person" else names.get(e["from"], e["from"])
            e["from_open"] = e["from"] if e["from"] in names else ""
            e["from_cwd"] = str((records.get(e["from"]) or {}).get("cwd") or "")  # its asker's key (§4.6, TD-1988)
            # the Reply dialog's line (§4.10 *When it is read*, TD-168): a reply reads as a note does,
            # but on a handed entry's thread, where it fills a seat on call as an ask does (TD-218)
            rw = (records.get(e["from"]) or {}).get("read_when") or {}
            e["reply_when"] = str((e.get("on_handed") and rw.get("refill")) or rw.get("note") or "")
            board_default(e, e["from"])
            # §4.5a **Inbox row: a look** (§4.10 *A look*, TD-292 slice 3): its screenshots, served
            # from the sender's record's repo — read off the loop, as each is a git read once a minute
            # (TD-300: from the sender's own host where that is not this one, through the home)
            if e.get("shots"):
                sender = records.get(e["from"]) or {}
                repo = str(sender.get("repo") or "")
                e["look_shots"] = await asyncio.to_thread(
                    look_shots,
                    e["shots"],
                    Path(repo).name if repo else "",
                    str(sender.get("host") or ""),
                    e.get("shots_at") or "",  # the look's commit and branch (TD-1307)
                    e.get("shots_ref") or "",
                )
                # §4.5a **Send to reviewer** (TD-292 slice 4b): the seat is the sender's team's
                # techlead (`look_seat`); a look already with one reads so. An orphaned look's team is its
                # stamp's (TD-2562), since its asker is gone
                team = str(e.get("team") or (e.get("orphaned") or {}).get("team") or "")
                seat, seat_name = look_seat(await self.defs(), team, fleet, here)
                if seat and not e.get("team"):
                    e["team"] = team  # the press names the team, as on any look
                look_review(e, seat, seat_name, handed_by)
            if isinstance(lb := e.get("looked_by"), dict) and lb.get("seat"):
                # the seat's reading names it by the name it is known by, as a sender is (§4.5a)
                e["looked_by"] = {**lb, "name": names.get(str(lb["seat"]), str(lb["seat"]))}
            if isinstance(e.get("pr"), int):  # §4.9b *The reader*: a held PR asked of the person (TD-093)
                sender = records.get(e["from"]) or {}
                e["pr_url"] = reviewmod.pr_url(sender.get("repo") or sender.get("dir"), e["pr"])
            _owing(e, records.get(e["from"]), at)
            # a lifting `ask` about a design with a question draws its answer as **Go now** (§4.4 *Go now lifts the
            # design and its builds*, TD-2027): the held builds its `about` names, as `lift_ask_target` reads it
            if e.get("kind") == "ask" and e.get("lift") and e.get("about") and not e.get("orphaned"):
                if lift_repos is None:
                    lift_repos = {}
                    with contextlib.suppress(Exception):
                        lift_repos = await self.repos()
                t = lift_ask_target(lift_repos, str(e["about"]), e.get("repo")) if lift_repos else None
                e["go_builds"] = list((t or {}).get("go_builds") or ())
            # §4.5a *Inbox row: orphaned question* (TD-216 slice 2): its asker is gone, so the row
            # is under the name it asked by, opens nothing, and says where an answer goes — the
            # standing, from the leases the fleet this page read carries
            if standing := mail.orphan_standing(e, fleet, at):
                e["from_name"] = str((e.get("orphaned") or {}).get("name") or e["from_name"])
                e["from_open"] = ""
                e["standing"] = standing
                if e.get("kind") == "steer":  # what its bound will do (§4.5a, TD-2861)
                    e["then"] = "then its default stands"
            e["age"] = _age(e.get("at"), at)  # the client keeps it ticking; this is what it opens on
            # §4.5 screen 6 *Layout* (TD-082): a duration is words from here, never a `…` the
            # client fills in — `left` for a `steer`'s bound, `until_words` for a snoozed entry,
            # whose row upgrades to the browser's own clock once the script runs.
            e["left"] = _left(e.get("bound"), at)
            e["until_words"] = _left(e.get("snoozed_until"), at)
            # §4.9b (TD-075 step 3): a question **passed up** is the asker's own entry, and the
            # passer — whose recommendation and suggested answers it carries — is named as a sender is
            rec = e.get("recommend")
            if e.get("passed_up") and isinstance(rec, dict) and rec.get("by"):
                e["passer_name"] = names.get(str(rec["by"]), str(rec["by"]))
                e["passer_names"] = _passer_names(e, names)
            # §4.9b: an *answered for you* row names **who asked** — the session Overrule writes
            # to — by the name it is known by, and opens it while it is here
            asker = str(_answered_of(e).get("asker") or "")
            if asker:
                e["asker_name"] = names.get(asker, asker)
                # Overrule writes to the asker, so its dialog's line is the asker's (TD-168)
                e["asker_when"] = str(((records.get(asker) or {}).get("read_when") or {}).get("note") or "")
                e["asker_open"] = asker if asker in names else ""
            # §4.9b *Remember this* (TD-663): the compose of a reply to a question the director passed, or of an
            # Overrule of a director's answer (its `answered` carries the level it answered at), draws the tick
            e["remember_ok"] = remember_ok(e)
            # §4.5a *Inbox row: answered for you* (TD-662): a director's answer cited from a preferences file draws
            # **Open file** on that file — the person's layer's, the package's, or a repo's in the home's checkout
            source = str(_answered_of(e).get("source") or "")
            if _answered_of(e).get("level") and "preferences" in source:
                e["pref_file"] = await asyncio.to_thread(prefs_mod.source_file, source) or ""
        # §4.10 *An entry handed to a seat* (TD-219): the holder's copy of each entry the person
        # handed, drawn under *Waiting on them* (or *Needs you*, once `blocked`) by its id
        got["handed"] = handed_rows(got.get("handed") or (), records, at)
        # a failed Put on the board or orphaned question's answer is its mail row's error line, held by the home
        # (§4.4 *A press is an operation*, TD-3242), and each row's signature, which the press sends back as `was`
        opsmod.lay_mail([*got["entries"], *(got.get("trail") or ())], await self.failed_ops())
        return got

    @timing.timed("ledger")
    async def ledger_view(
        self, fleet: list[dict[str, Any]] | None, inbox: Any = (), handed: Any = (), rev: Any = None
    ) -> dict[str, Any]:
        """The ledger's rows of *Later* (§4.5 screen 6, TD-368, TD-565) from the home's repo facts and the
        definitions' team per repo; empty when either cannot be read — nothing is then drawn. `inbox` is the
        person inbox's entries (`person_inbox`'s), which draw a held entry the person answered as *answered —
        waiting on <asker>* (TD-1316), and `handed` its `handed` list, which draws an entry a step was handed for
        *handed to <seat>* (TD-1660), and `rev` the person inbox's, which tells the build's kept rows when they moved
        (TD-3245). The Queue draws these rows on their cards (TD-771).

        Where the rows are kept (TD-3192) this is their read, and the arguments are the build's own; elsewhere it
        derives, off the loop."""
        if (mine := await self.mine()) is not None:
            return mine["ledger"]
        if (built := _BUILT.get()) is not None and "ledger" in built:  # the build's own, derived once (TD-3217)
            return built["ledger"]
        if fleet is None:  # the fold's, which asks for the records only where it derives (TD-3917)
            fleet = []
            with contextlib.suppress(HTTPException):
                fleet = await self.call("list")
        repos: dict[str, Any] = {}
        named: dict[str, str] = {}
        with contextlib.suppress(Exception):
            repos = await self.repos()
        with contextlib.suppress(Exception):
            # a switched team's too: the Queue's Teams picks filter by it (§4.9d, TD-2584)
            named = repo_teams(await self.defs(), host_name(), uiconf.switched_teams())
        # the build's derives again only the repos whose reading, or what they read beside it, moved (TD-3245)
        kept = self.for_you_kept if built is not None else None
        lf = await timing.off(ledger_for_you, repos, fleet, named, None, inbox, handed=handed, kept=kept, inbox_rev=rev)
        opsmod.lay(opsmod.ledger_rows(lf), await self.failed_ops())  # as a board row's (TD-3193)
        return lf

    async def card(self, id: str, words: bool) -> dict[str, Any] | None:
        """One Queue card whole (§4.7 *`ao card`*, §4.4 *One owner*, TD-1411): the one read behind both of `ao
        card`'s roads — the `queue` RPC whole and the `list` RPC, `card_mail` with `raw`, then `card_view`. It sets
        the reading the Queue page sets (`REPOS_OMIT_INBOX`) over a repo memo: a request's (the endpoint, whose
        middleware has read the settings), else one of its own, with the person's display settings read as `ao
        inbox --counts` reads them. A read the home refuses raises `CardRefused`; it adds no suppression of its own."""
        if _REPOS_MEMO.get() is not None:
            repos_omit(REPOS_OMIT_INBOX)
            return await self._card(id, words)
        token = _REPOS_MEMO.set({"omit": REPOS_OMIT_INBOX})
        try:
            with contextlib.suppress(Exception):  # display settings: a failed read keeps the defaults
                uiconf.set_read(await self.call("settings"))
            return await self._card(id, words)
        finally:
            _REPOS_MEMO.reset(token)

    async def _card(self, id: str, words: bool) -> dict[str, Any] | None:
        try:
            queue = await self.call("queue")
        except HTTPException as e:
            raise CardRefused("down" if e.status_code == 503 else "no_queue", str(e.detail)) from e
        wait_for_queue(queue)  # the card's mail is read at or past its cards (TD-3217)
        token = _ROWS_DERIVE.set(True)  # before a first build, derived: `ao card` has no loading note (TD-3217)
        try:
            fleet = await self.call("list")
            _, mail = await card_mail(self, fleet, card_index(queue), queue.get("cards") or (), raw=True)
        except HTTPException as e:
            raise CardRefused("down" if e.status_code == 503 else "refused", str(e.detail)) from e
        finally:
            _ROWS_DERIVE.reset(token)
        return card_view(queue, mail, id, datetime.now(UTC), fleet, words=words)

    async def counts_now(self, watching: bool) -> dict[str, Any]:
        """The top bar's numbers (`INBOX_COUNTS`) from the Inbox's own sections, nothing rendered
        (TD-611 slice 1), the classification on a worker thread (slice 2): what `counts` holds and
        pushes (§4.4 *The Inbox's counts*, TD-616). With the host agent down, the shape that says so —
        no number claimed, the reason in words. Outside a request (the keeper's recount, `ao inbox
        --counts`) it holds a `repos` memo of its own, so the recount reads the reading once, as the
        Inbox does (TD-746)."""
        if (memo := _REPOS_MEMO.get()) is not None:
            if not memo:  # a request that has read nothing yet: the Inbox's reading
                memo["omit"] = REPOS_OMIT_INBOX
            return await self._counts_now(watching)
        token = _REPOS_MEMO.set({"omit": REPOS_OMIT_INBOX})
        try:
            return await self._counts_now(watching)
        finally:
            _REPOS_MEMO.reset(token)

    async def _counts_now(self, watching: bool) -> dict[str, Any]:
        # counted from the kept sections (§4.4 *The Inbox's counts*, TD-3262), the holds dropped: no section derived.
        # Looking is the build's, a poll's and a page's that becomes visible (`looking`), never the recount's
        if self.rows is not None and (kept := await self.inbox_kept()) is not None:
            if kept["down"] is not None:
                return {**COUNTS_DOWN, "why": f"host agent unreachable since {kept['down']}"}
            # the Org's *asked you* lines, which each delta draws (TD-354), less the held rows
            self.needs_cache["rows"] = kept["sections"]["needs"]
            return counts_of(kept["sections"], await chip_build(self.call))
        token = _ROWS_DERIVE.set(True)  # before a first build, derived: a number is never claimed of no rows (TD-3217)
        try:
            return await self._counts_derived(watching)
        finally:
            _ROWS_DERIVE.reset(token)

    async def _counts_derived(self, watching: bool) -> dict[str, Any]:
        try:
            fleet = await self.call("list")
            choices = board_choices()  # once for the recount (§4.5 *Page loads*, TD-879)
            got, states = (
                await self.person_inbox(fleet, watching=watching, choices=choices),
                await self.person_states(fleet),
            )
        except HTTPException as e:
            if e.status_code != 503:
                raise
            return {**COUNTS_DOWN, "why": str(e.detail)}
        hz, _ = await self.board_view(choices)
        build = await chip_build(self.call)
        cards = await self.queue_cards()
        # the request's own work, named (§4.5 *The Inbox's own time*, TD-3261), the sections off the loop
        with timing.step("sections"):
            hz = with_standings(hz, fleet)
            sections = await asyncio.to_thread(
                inbox_sections,
                got["entries"],
                states=states,
                trail=got.get("trail") or (),
                attention_snoozed=got.get("attention_snoozed"),
                stops=got.get("stops"),
                handed=got.get("handed") or (),
                boards=hz["due"] + hz["waiting"],
                snoozed=hz["snoozed"],
                fleet=fleet,
                cards=cards,
                archived_week=got.get("archived_week") or 0,
            )
            counted = counts_of(sections, build)
        self.needs_cache["rows"] = sections["needs"]  # the Org's *asked you* lines, as the full read keeps it (TD-354)
        return counted


def create_app() -> FastAPI:  # noqa: C901 — TD-3731
    app = FastAPI(title="shiftlead")

    @app.get(f"/static/{helpmod.HELPS_JS}", include_in_schema=False)
    async def helps_js(request: Request) -> Response:
        """`helps.js` (§4.5 *Page loads*: *Each fixed text once a page*, TD-3298): written from `help.py`'s table,
        not a file, and served as a static file is — kept a year where its URL carries the `?v=` hash, gzipped by
        `_Gzip`. Routed before the mount, which would answer it 404."""
        hashed = bool(request.query_params.get("v"))
        cache = "public, max-age=31536000, immutable" if hashed else "no-cache"
        return Response(helpmod.helps_js(), media_type="text/javascript", headers={"Cache-Control": cache})

    app.mount("/static", _Static(directory=str(HERE / "static")), name="static")

    @app.get("/sw.js", include_in_schema=False)
    async def service_worker() -> Response:
        """The push service worker (§4.10 *The service worker*, TD-1305), served at the root so its scope is
        the whole app, and revalidated on every load (`no-cache`) so a new worker is taken at once."""
        body = await asyncio.to_thread((HERE / "static" / "sw.js").read_bytes)
        return Response(body, media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    app.add_middleware(_WsAttemptLog)
    app.add_middleware(_Gzip)

    rd = Readings()
    call = rd.call
    defs, seats_of, repo_facts, identity_info = rd.defs, rd.seats_of, rd.repo_facts, rd.identity_info
    board_items, board_view, person_states = rd.board_items, rd.board_view, rd.person_states
    person_waits, person_inbox, counts_now, needs_cache = (
        rd.person_waits,
        rd.person_inbox,
        rd.counts_now,
        rd.needs_cache,
    )

    settings_at = {"at": 0.0}
    settings_reads: set[asyncio.Task[None]] = set()  # the reads made beside a request: a bare task may be collected

    async def read_settings() -> None:
        try:
            uiconf.set_read(await call("settings"))
        except Exception:  # noqa: BLE001 — a read that failed keeps the last answer; it never costs the page
            log.debug("the settings read failed; the last person: stands", exc_info=True)

    @app.middleware("http")
    async def person_settings(request: Request, call_next: Any) -> Any:
        """The person's own (`person:` in the home's `settings.yml`, design §5, TD-146) read through
        the agent's `settings` read at most once in `DEFS_TTL` seconds, before a page is drawn — the
        editor button every card and Focus header draws comes from it. A failed read keeps the last.
        Not before `/settings`, whose own read stands for this one (TD-4780).
        Each request gets its own `repos` memo here (TD-739). The rows' keeper runs from the first request on
        (TD-3192). A request names the counts the page holds from its last press (`rows.COOKIE`), which its reads of
        the kept rows wait for; a press's call whose write moved a count was answered with them, which ask the keeper
        for a build and go back to the page for its re-reads, however the press ended — a press being a request that
        is not a read (TD-3217)."""
        _REPOS_MEMO.set({})
        _ROWS_AT.set(rows_mod.said(_unpack(request.cookies.get(rows_mod.COOKIE))))
        reads: dict[str, Any] = {}
        _ROWS_DEADLINE.set(reads)  # its reads of the kept rows wait `rows.WAIT` in all (TD-3217)
        # the pressing page's own re-read sends its press serial back, and alone waits on it (TD-3262)
        press = request.query_params.get("press") or ""
        _ROWS_PRESS.set(int(press) if press.isdigit() else 0)
        write = request.method not in ("GET", "HEAD", "OPTIONS")
        body: Any = {}
        if write and request.headers.get("content-type", "").startswith("application/json"):
            with contextlib.suppress(Exception):  # read once here for `HOLDS`; the endpoint is handed the same bytes
                body = json.loads(await request.body() or b"{}")
        box: dict[str, Any] = {}
        client_mod.counts_box.set(box)  # the endpoint's context is a copy of this one: the box is shared
        rd.rows.start()
        now = time.monotonic()
        # the Settings page reads `settings` itself, so none is made before it (§4.5 *The Settings page's own time*)
        unread = not (request.url.path == "/settings" or request.url.path.startswith("/static"))
        if unread and now - settings_at["at"] > DEFS_TTL and _ASKS_SETTINGS.fullmatch(request.url.path):
            # the Sessions and Repo pages ask it beside their other reads and wait for it (§4.5 *The Sessions page's
            # own time*, *The Repo page's own time*)
            settings_at["at"] = now
            request.state.settings_due = True
        elif unread and now - settings_at["at"] > DEFS_TTL:
            # a fold's read and the panel's do not wait for a read that is only due again (§4.5 *Page loads*,
            # TD-3917); one never made, or made stale by a write here, is waited for as a page's is (TD-174)
            beside = bool(settings_at["at"]) and _NOT_HELD_BY_SETTINGS.fullmatch(request.url.path)
            settings_at["at"] = now
            if beside:
                # a context of its own: its RPC is no step of this request's `Server-Timing`
                task = asyncio.create_task(read_settings(), context=contextvars.Context())
                settings_reads.add(task)
                task.add_done_callback(settings_reads.discard)
            else:
                await read_settings()
        response = None
        try:
            response = await call_next(request)
            return response
        finally:  # done, refused or failed: a write's counts move what a row draws (TD-3192, TD-3217)
            if write:
                pressed(request, response, body if isinstance(body, dict) else {})
            elif press and response is not None and "after" in reads:  # built after the press it sent, or not
                response.headers["X-Rows-After"] = "1" if reads["after"] else "0"
            # a page's read is never a press: whatever a call under it was answered with, it names nothing to wait for
            if (counts := box.get("counts")) is not None and write:
                rd.rows.stir()
                if response is not None:
                    response.set_cookie(
                        rows_mod.COOKIE,
                        _pack(counts),
                        max_age=rows_mod.COOKIE_AGE,
                        path="/",
                        httponly=False,  # the page writes it too, from an operation's end (`AO.rowsAt`, TD-3255)
                        samesite="strict",
                    )

    def pressed(request: Request, response: Any, body: Mapping[str, Any]) -> None:
        """A write this process answered (§4.5 *A press asks a build*, TD-3262): but for `NO_WAIT`'s, a build at once
        and a press serial (`X-Rows-Press`), which only the pressing page's re-read sends back; answered with a
        success, the rows its action takes away (`HOLDS`) held out of every read until a build begun after it."""
        scope = request.scope
        key = press_key(scope.get("route"), scope.get("path_params") or {})
        if key is None or key in NO_WAIT:
            return
        serial = rd.rows.press()
        if response is None:
            return
        response.headers["X-Rows-Press"] = str(serial)
        if key in HOLDS and 200 <= response.status_code < 300:
            with contextlib.suppress(Exception):  # a body the action cannot read holds nothing
                rd.rows.hold(HOLDS[key](scope.get("path_params") or {}, body, rd.rows.peek()), serial)

    # this UI's own standing with the host agent (§4.8a *The UI must not run under a pane*, TD-2456)
    who_last = {"note": ""}

    def say_who(request: Request, who: Any = None) -> None:
        """The page's banner from the `whoami` answer `who`; the last note where there is none."""
        if who is not None:
            who_last["note"] = who_note(who)
        request.state.who_note = who_last["note"]

    async def read_who(request: Request) -> None:
        who = None
        try:
            who = await call("whoami")
        except Exception:  # noqa: BLE001 — the host agent down or too old to answer: it never costs the page
            log.debug("the whoami read failed; the last note stands", exc_info=True)
        say_who(request, who)

    @app.middleware("http")
    async def who_am_i(request: Request, call_next: Any) -> Any:
        """The `whoami` read before each page is drawn, never from a cache: the page the stream's return reloads
        after a quick host agent restart has the new answer. A read that failed keeps the last note. A route in
        `_ASKS_WHOAMI` asks it beside its other reads."""
        path = request.url.path
        if (
            request.method == "GET"
            and not _ASKS_WHOAMI.fullmatch(path)
            and not path.startswith(("/static", "/api/", "/sw.js"))
        ):
            await read_who(request)
        return await call_next(request)

    @app.exception_handler(HTTPException)
    async def undrawn_page(request: Request, exc: HTTPException) -> Any:
        """A page's refusal, while the banner stands, is a page that draws it (§4.8a, TD-2456): a read the host
        agent refuses this UI (the person's Inbox) must not cost the line that says why. The status stays, and
        a page's part, an endpoint's answer and every refusal with no banner are FastAPI's own JSON."""
        page = getattr(request.scope.get("route"), "response_class", None) is HTMLResponse
        if request.method == "GET" and page and _who_ctx(request)["who_note"] and not request.query_params.get("part"):
            return templates.TemplateResponse(
                request,
                "undrawn.html",
                {
                    "why": str(exc.detail),
                    "host": host_name(),
                    "active": "",
                    "usage": await chip_usage(call),
                    "build_chip": await chip_build(call),
                    "volatile": hosts.local_host().volatile,
                },
                status_code=exc.status_code,
                headers=exc.headers,
            )
        return await http_exception_handler(request, exc)

    @app.middleware("http")
    async def server_timing(request: Request, call_next: Any) -> Any:
        """Each page route's `Server-Timing` (§4.5 *Page loads*, *Measured on every load*; TD-881): its RPCs by
        name, the person inbox, the board and ledger reads, the render and the total, the person's settings
        read included — the outermost of the page's middleware, so the total is the whole request's. The
        last twenty per route are kept in memory (`timing.RECENT`). Every route a press sends — any method but
        GET — is timed the same way, kept under its method and route (§4.5 *Responsiveness*, TD-3191). A page's
        or a press's also says its `lag`, how long the UI's loop could run nothing while it ran (`timing.LAG`,
        TD-3261), and a route in `timing.LINED` has its figures kept in the press file, after its answer is sent
        (TD-4790)."""
        if request.method != "GET":
            steps, t0 = timing.begin(lag=True), time.perf_counter()
            response = await call_next(request)
            scope = request.scope
            key = timing.press_key(request.method, scope.get("route"), scope.get("path_params") or {})
            if key is not None:
                response.headers["Server-Timing"] = timing.finish(steps, key, (time.perf_counter() - t0) * 1000)
                if key in timing.LINED:  # run off the loop once the answer is sent, so the press waits for none of it
                    kept = dict(timing.RECENT[key][-1])  # this request's: no await since `finish`
                    response.background = BackgroundTask(timing.keep_route, paths.home(), key, kept)
            return response
        request.state.asked = asked_now()  # before anything is read, on every page (TD-4774)
        qp = request.query_params
        counts, sent = qp.get("counts") == "1", qp.get("sent") == "1"
        key = timing.route_key(request.url.path, bool(qp.get("part")), counts, sent)
        if key is None:
            return await call_next(request)
        steps, t0 = timing.begin(lag=True), time.perf_counter()
        response = await call_next(request)
        response.headers["Server-Timing"] = timing.finish(steps, key, (time.perf_counter() - t0) * 1000)
        if rd.rows.took_ms is not None:  # the kept rows' last build, for a reader (TD-3192; told by TD-3217)
            response.headers["X-Rows-Build"] = f"{rd.rows.took_ms:.1f}"
            if rd.rows.work_ms is not None:  # …less its wait for the host agent's answers (TD-3411)
                response.headers["X-Rows-Work"] = f"{rd.rows.work_ms:.1f}"
        return response

    @app.post("/api/timing")
    async def press_timing(request: Request) -> dict[str, Any]:
        """A press's figures from the page that timed it (§4.5 *Responsiveness*, *How it is known*; TD-3191): kept
        by control in memory and appended to the home's `press-timings.jsonl`. A malformed one is a 422."""
        try:
            rec = timing.press_record(json.loads(await request.body() or b"null"))
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        await asyncio.to_thread(timing.keep_press, paths.home(), rec)
        return {"kept": True}

    @app.get("/api/ops")
    async def ops_read(ids: str = "", running: bool = False) -> dict[str, Any]:
        """The operations a page waits on, by the `id`s it made (§4.4 *A press is an operation*, TD-3193), and the
        home's start time: a page asks on a load and with each poll where it has no stream. One the home no longer
        knows is absent from `ops`. `running=1` asks instead for every operation now running, by which a page draws the
        starts under way (TD-3523). A start's carries `starting` either way (`ops.told`)."""
        want = [i for i in (x.strip() for x in ids.split(",")) if i][:50]
        got = await (call("ops") if running else call("ops", ids=want))
        if not running:
            await _marks_after_ops(home_reading, got["ops"])
        ops = [opsmod.told(o) for o in got["ops"] if not running or o.get("state") == "running"]
        return {**got, "ops": ops}

    @app.get("/api/timing")
    async def timing_read() -> dict[str, Any]:
        """The page loads' and press routes' `Server-Timing` by route and the presses' figures by control."""
        return await asyncio.to_thread(timing.readings, paths.home())

    async def team_rows(sessions: list[dict[str, Any]], repos: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        """The definitions' rows for a delta's headers."""
        return teamrun.rows(await defs(), sessions)

    flow_cache: dict[str, Any] = {"flows": {}}

    async def flow_views(sessions: list[dict[str, Any]], org: orgmod.Org | None = None) -> dict[str, Any]:
        """Each team's `teamrun.flow_view` (§4.9c *What this replaces*, the first shape's "What is shown", *Switching*):
        read when the Sessions page
        is drawn and after an Apply, off the loop, and kept for the deltas — a plan reads files (a
        node team's over the link), so a delta never reads it. A node draws none: the org is the
        home's (§4.4a). A failed read keeps the last."""
        if hosts.is_node():
            return {}
        here = host_name()

        def read() -> dict[str, Any]:
            with timing.step("flows"):  # each team's plan, its files and its RPCs: a page's step (TD-893)
                o = org or org_here()[0]  # fresh, as the page's strip reads it: not the deltas' cached definitions
                out: dict[str, Any] = {}
                # every team: one with no `flows:` is read on its seats alone, and only while live (TD-399)
                for n in o.teams:
                    try:  # one team that fails to read costs its own header the flow, not every team's
                        out[n] = teamrun.flow_view(rpc, o, n, here, sessions)
                    except Exception:  # noqa: BLE001
                        log.debug("team %s: its flows were not read", n, exc_info=True)
                return out

        def stages_read() -> dict[str, Any]:
            """Each team's flow's stages for its chips (§4.9c *A claim's chip is its stage*, TD-704): read against
            the team's `repo` from this home's checkout, as the Repo board reads them — a node team's is not read."""
            o = org or org_here()[0]
            got: dict[str, Any] = {}
            for n, t in o.teams.items():
                root = o.checkout(t.repo, here) if not t.host or t.host == here else None
                try:
                    got[n] = repo_board.team_stages(o, [n], str(Path(root).expanduser()))[0][1] if root else None
                except Exception:  # noqa: BLE001 — a team whose flow is not read reads its roles in grey
                    got[n] = None
            return got

        try:
            flow_cache["flows"] = await asyncio.to_thread(read)
        except Exception:  # noqa: BLE001 — a read that failed keeps the last; it never costs the page
            log.debug("the flows read failed; the last reading stands", exc_info=True)
        try:
            refill(cards_mod.FLOW_STAGES, await asyncio.to_thread(stages_read))
        except Exception:  # noqa: BLE001 — as the flows' read: the last reading stands
            log.debug("the flows' stages read failed; the last reading stands", exc_info=True)
        # what every card a delta draws reads of it (`cards.flow_mark`): the flow by team, the acts by id
        got = flow_cache["flows"]
        refill(cards_mod.FLOWS, {n: str(v["flow"]) for n, v in got.items() if v.get("flow")})
        acts = {
            str(d["id"]): str(d.get("act") or "")
            for v in got.values()
            for d in v.get("differences") or []
            if d.get("id")
        }
        refill(cards_mod.FLOW_ACTS, acts)
        whats = {
            str(d["id"]): [str(w) for w in d.get("what") or ()]
            for v in got.values()
            for d in v.get("differences") or []
            if d.get("id")
        }
        refill(cards_mod.FLOW_WHATS, whats)
        to = {str(d["id"]): str(d["to"]) for v in got.values() for d in v.get("differences") or [] if d.get("to")}
        refill(cards_mod.FLOW_RENAMES, to)
        return got

    async def group_heads(
        known: dict[str, dict[str, Any]],
        repos: Mapping[str, Any] | None = None,
        doing: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]] | None:
        """The team groups as the events stream ships them (design §4.5a **team groups**): per group
        its key, the member ids in order, and the header rendered by the same template the page
        uses — so the client moves cards between groups and swaps headers without composing any
        markup of its own. `None` means "flat grid", exactly as the page renders it."""
        return (await heads(known, repos, doing))["groups"]

    async def heads(
        known: dict[str, dict[str, Any]],
        repos: Mapping[str, Any] | None = None,
        doing: Mapping[str, Any] | None = None,
        wrap: Callable[[dict[str, Any]], Any] = dict,
    ) -> Any:
        """What a making draws for the page's layout: the groups (`group_heads`) and the
        rollup's markup (§4.5a *Sessions: rollup*, TD-176 slice 4), both from one grouping of the fleet."""
        fleet = list(known.values())
        seats, waits = await seats_of(fleet), await person_waits()  # *waiting* (§4.2, TD-428)
        repos = None if repos is None else dict(repos)  # read on a thread, so the outer map is this making's own
        rows = await team_rows(fleet, repos)
        await home_reading()  # the balance and started marks below, read at most once in `DEFS_TTL`
        flows, balance, needs = flow_cache["flows"], work_cache["balance"], rd.asked_rows()
        team_marks = work_cache["team_marks"]  # the started marks, read beside `work` (§4.9d, TD-2573)
        spend = await rd.team_spend()  # each header's *spend* figure (TD-832)
        projects = list((await defs()).projects.values())

        def build() -> Any:
            with reading_mod.one_reading():  # what every card reads is read once (§4.5 *The Sessions page's own time*)
                return made()

        def made() -> Any:
            vs = [view(s, fleet, seats=seats, repos=repos, waits=waits) for s in fleet]
            groups = team_groups(
                vs,
                rows,
                repos,
                doing,
                flows,  # the page load's reading: a delta reads no plan
                balance,  # the home's balance marks, read beside `work` (TD-330)
                needs,  # a member's open ask to the person: its team's *asked you* line (TD-354)
                spend,
                team_marks=team_marks,
            )
            # the layout made once, for the groups and the rollup's rows (TD-1204)
            layout = org_layout(groups, repos, projects, vs)
            ro = templates.get_template("rollup.html").render(ro=rollup(layout, vs))
            return wrap({"groups": render_heads(layout), "rollup": ro})  # digested on this thread (§4.5)

        # off the loop (TD-670): a view of every record and every header rendered held the loop up to
        # ~300 ms a regroup on the live home with a Sessions page open; the events run calls this under
        # its lock, so no delta changes `repos` or `doing` while the thread reads them
        return await asyncio.to_thread(build)

    work_cache: dict[str, Any] = {"at": 0.0, "balance": None, "team_marks": None}

    async def home_reading(fresh: bool = False) -> None:
        async def read() -> None:
            got: dict[str, Any] = {}
            with contextlib.suppress(Exception):
                got = dict(await call("host"))
            with contextlib.suppress(Exception):  # the teams' stop times, for the headers a delta re-renders (TD-337)
                uiconf.set_read(await call("settings"))
            work_cache.update(
                at=time.monotonic(),  # from when it was had (TD-2500)
                balance=dict(got.get("balance") or {}),
                # a read that failed keeps the last marks: without them a card loses its Start or Wind down
                team_marks=got.get("team_marks") if got else work_cache["team_marks"],
            )

        due = fresh or work_cache["balance"] is None or time.monotonic() - work_cache["at"] > DEFS_TTL
        # `fresh` is an answer's own read, waited on anywhere; the events run draws from the last, and the
        # headers again once a read moves it (TD-2500)
        marks = ("balance", "team_marks")
        have = work_cache["balance"] is not None and not fresh

        def value() -> Any:
            # the marks the headers draw; the settings read with them tell the runs themselves (`uiconf.listen`)
            return None if work_cache["balance"] is None else tuple(work_cache[k] for k in marks)

        await refresh(work_cache, due, have, read, value=value)

    def note_refused(refused: bool) -> None:
        if refused != rd.asks_refused:
            rd.asks_refused = refused
            rd.tell_asks()

    h = SimpleNamespace(
        call=call,
        render_card=render_card,
        defs=defs,
        team_rows=team_rows,
        home_reading=home_reading,
        person_waits=person_waits,
        read_who=read_who,
        say_who=say_who,
        read_settings=read_settings,
        kept_sections=rd.kept_sections,
        asked_rows=rd.asked_rows,
        note_refused=note_refused,
        seats_of=seats_of,
        group_heads=group_heads,
        heads=heads,
        flow_views=flow_views,
        repo_facts=repo_facts,
        repos=rd.repos,  # the `repos` reading, once per request (TD-739)
        repo_roots=rd.repo_roots,  # its `{name: root}`, a question's asker's repo (TD-1509)
        mail_records=rd.mail_records,  # the records a mail fold and the Focus Inbox panel draw with (TD-3962)
        kept_records=rd.kept_records,  # …and as kept, None where none are: the Settings page's (TD-4780)
        identity_info=identity_info,
        person_states=person_states,
        person_inbox=person_inbox,
        board_items=board_items,
        board_view=board_view,
        board_all=rd.board_all,  # every open board row, a Queue card's fold read by its key (TD-891)
        settings_at=settings_at,  # the person's settings read's clock: a write here resets it (TD-174)
        queue_cards=rd.queue_cards,  # where an Inbox row is drawn (§4.5 screen 6, TD-771)
        ledger_view=rd.ledger_view,  # the ledger's rows of *Later*, which the Queue draws on their cards (TD-771)
        card=rd.card,  # one Queue card whole, `ao card`'s read (§4.7, TD-1411)
        kept=rd.kept,  # the kept rows, at or past what the request names (TD-3192, TD-3217)
        inbox_kept=rd.inbox_kept,  # …and their Inbox part, holds applied (TD-3262)
        boxes=rd.boxes,  # …and its boxes as kept drawn (TD-4820)
        inbox_rev=lambda: rd.rows.inbox_rev if rd.rows is not None else None,  # its revision now (TD-3262)
        looking=rd.looking,  # the person inbox's `watching` read, its answer set aside (TD-3262)
        mine=rd.mine,  # …and the person's view of them: the cards' mail (TD-3217)
        pair=rd.pair,  # …and the kept pair a Queue or card page draws (TD-4704)
        found=rd.found,  # the find's index of the kept rows, made at an ask where they have none (TD-3942, TD-4157)
        rows_down=lambda: rd.rows.down if rd.rows is not None else None,
        team_spend=rd.team_spend,  # each team card's *spend* figure (TD-832)
        failed_ops=rd.failed_ops,  # a page's failed presses, laid over the Repo page's For you rows (TD-3193)
        needs_cache=needs_cache,  # the Inbox's needs rows for the Org's *asked you* lines (TD-354)
        # the Inbox's counts, kept once and pushed (§4.4, TD-616); `LocalClient` read when it connects
        # Looking at once where the counts are the kept rows' (TD-3262)
        counts=CountsKeeper(counts_now, client=lambda: LocalClient(), omit=REPOS_OMIT_ASK, look=rd.look_kept),
    )

    # the rows a page draws, kept for the life of this process and pushed as `rows` on the counts' streams; the
    # counts are counted from them, so a move recounts (§4.4 *The rows a page draws*, TD-3192)
    def rows_moved() -> None:
        h.counts.stir()
        rd.tell_asks()

    rd.rows = h.rows = RowsKeeper(
        rd.rows_build,
        client=lambda: LocalClient(),
        streams=lambda: h.counts.streams,
        moved=rows_moved,
        omit=REPOS_OMIT_ASK,
        parts=rows_parts,  # `rev` and the Inbox's own `inbox_rev` (TD-3262)
        present=rows_present,  # …and whether a hold that ends leaves its row standing
        of_reading=reading_step,  # the Queue's view of the `queue` reading, once a build (TD-4824)
        repo_parts=lambda got, queue: listnews.repo_parts(got, queue, got.get("roots") or {}, PERSON),
        index=rows_index,  # the find's index, made after the rows are kept and only while the find is in use (TD-4157)
        boxes_of=rows_boxes,  # the Inbox's boxes, drawn after the rows are kept and while a page is open (TD-4820)
        # each build's time, a `rows` line in the home's rows file — never the press file, whose presses it would
        # push out — its `told_ms` judged by the smoke against two seconds (TD-3581)
        keep=lambda rec: timing.keep_build(paths.home(), rec),
    )
    rd.watching = lambda: h.counts.watching  # the build reads the person inbox with `watching` (TD-3262)
    uiconf.listen(h.rows.settings_changed)  # the settings say what a row draws (`board_show`, the switched teams)
    for register in (
        _pages_routes,
        _new_routes,
        _sessions_routes,
        _teams_routes,
        _inbox_routes,
        _help_routes,
        _settings_routes,
        _stream_routes,
    ):
        register(app, h)
    return app


def _pages_routes(app: FastAPI, h: SimpleNamespace) -> None:  # noqa: C901 — whole: it only registers this page's routes, and each of them is counted by itself
    """The Sessions page and Focus (design §4.5)."""
    call, seats_of, identity_info, board_items = h.call, h.seats_of, h.identity_info, h.board_items
    repo_facts, board_view, flow_views = h.repo_facts, h.board_view, h.flow_views

    def from_run(at: Mapping[str, Any] | None) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """The repo readings and the Doing log as the live events run holds them, a copy of the outer map alone: each
        only where the run's seed is in and that read of it was answered, and the readings only where each repo's `n`
        is at or past the counts the request names. None for what the load asks for itself (§4.5 *The Sessions page's
        own time*, TD-4743)."""
        run = h.fan.run
        if run is None or run.task is None or run.task.done() or run.state is None:
            return None, None
        st = run.state
        have = {"n": {root: v.get("n") for root, v in st.repos.items() if isinstance(v, dict)}}
        repos = dict(st.repos) if st.had["repos"] and readcount.at_or_past(have, {"n": (at or {}).get("n")}) else None
        return repos, (dict(st.doing) if st.had["doing"] else None)

    def no_mail(request: Request, info: Mapping[str, Any]) -> bool:
        """Whether a refused `inbox` is no mail rather than the page's refusal: a node whose link is down refuses the
        mailbox (§4.4a), and the home refuses a UI the banner says is not the person's (§4.8a)."""
        return info.get("mode") == "node" or bool(_who_ctx(request)["who_note"])

    async def asked_together(request: Request) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
        """Every read a load of the Sessions page waits on, asked at once, each answer or the failure it met by name,
        with the repo readings and the Doing log it took from the events run (§4.5 *The Sessions page's own time*)."""
        taken_repos, taken_doing = from_run(_ROWS_AT.get())
        tasks: dict[str, asyncio.Task[Any]] = {}

        async def settle(answer: dict[str, Any] | HTTPException) -> dict[str, Any] | None:
            # which it was is known once `whoami` and `host` have answered, and the reads asked before it decide first
            await asyncio.wait([tasks[k] for k in ("who", "list", "usage", "host")])
            if any(tasks[k].exception() is not None for k in ("list", "usage", "host")):
                return None
            if not isinstance(answer, HTTPException):
                return waits_of(answer.get("entries") or [])
            return {} if answer.status_code != 503 and no_mail(request, tasks["host"].result()) else None

        asks: dict[str, Awaitable[Any]] = {
            "who": h.read_who(request),
            "list": call("list"),
            "usage": call("usage"),
            "gate": call("gate"),
            "host": call("host"),
            "inbox": h.person_waits(fresh=True, settle=settle),
            "identity": identity_info(),
            "defs": h.defs(),
            "seats": h.team_spend(),  # reads the home only where the last reading is past its time
        }
        if getattr(request.state, "settings_due", False):
            asks["settings"] = h.read_settings()
        if taken_repos is None:
            asks["repos"] = h.repos()
        if taken_doing is None:
            asks["doing"] = call("doing_log")
        tasks.update({k: asyncio.ensure_future(v) for k, v in asks.items()})
        # every answer is waited for before any is acted on, a refusal among them
        got = dict(zip(tasks, await asyncio.gather(*tasks.values(), return_exceptions=True), strict=True))
        return got, taken_repos, taken_doing

    DECIDING = ("list", "usage", "host", "inbox")  # the reads whose failure decides the page, in the order asked

    def decided(request: Request, got: dict[str, Any], answer: Any) -> tuple[int, bool, bool]:
        """Which failure decides a load of the Sessions page (§4.5 *The Sessions page's own time*): of `list`, `usage`,
        `host` and `inbox` the first that failed, those after it counting as not asked. Answers its place in that order
        (4: none failed), whether the host agent is down and whether the mail was refused as no mail; any other
        refusal is raised. Keeps the refused mark the *asked you* lines read."""
        answers = {**got, "inbox": answer}
        first = next((i for i, k in enumerate(DECIDING) if isinstance(answers[k], BaseException)), len(DECIDING))
        agent_down = refused = False
        if first < len(DECIDING):
            failed = answers[DECIDING[first]]
            if isinstance(failed, HTTPException) and failed.status_code == 503:
                agent_down = True
            elif DECIDING[first] == "inbox" and isinstance(failed, HTTPException) and no_mail(request, got["host"]):
                refused = True
            else:
                if DECIDING[first] == "inbox":
                    h.note_refused(False)
                raise failed
        for k in ("identity", "defs"):
            if isinstance(got[k], BaseException):
                raise got[k]
        if not agent_down:
            h.note_refused(refused and bool(_who_ctx(request)["who_note"]))
        return first, agent_down, refused

    def readings_of(
        got: dict[str, Any], taken_repos: dict[str, Any] | None, taken_doing: dict[str, Any] | None
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """The load's repo readings and Doing log, taken from the events run or asked: one asked that failed reads as
        none, the facets' *no repo here* (TD-176). The repos are the load's one reading of them from here on."""
        asked_repos = got["repos"] if taken_repos is None else taken_repos
        asked_doing = got["doing"] if taken_doing is None else taken_doing
        repos = {} if isinstance(asked_repos, BaseException) else asked_repos
        doing = {} if isinstance(asked_doing, BaseException) else asked_doing
        entryid.learn(repos)
        if (memo := _REPOS_MEMO.get()) is not None:
            memo.update(got=repos, at=time.monotonic())
        return repos, doing

    async def home_rows(
        info: dict[str, Any] | None,
        sessions: list[dict[str, Any]],
        strip: dict[str, Any],
        repos: dict[str, Any],
        vs: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """The rows the home's own readings put in *Needs you*, for a load that makes its sections."""
        got = info or {}
        home = str(got.get("home") or hosts.home_name())
        # §4.5a *Inbox row: promote* (TD-132 slice 3): the same rows the Inbox counts, from the
        # `host` reading this page already took, so the top bar and the Inbox cannot disagree
        rows = promote_rows(got.get("promotes"))
        # …and a red PR of a repo no team services, and after the cut-over a fork's sync (§4.5a, TD-613, TD-2165)
        rows += red_pr_rows(repos, sessions, cut_over=await asyncio.to_thread(teamstore.first_shape_off))
        # …and a job or audit that stopped and waits on the person (§4.5a *Inbox row: a notice*, TD-3599)
        rows += notice_rows(repos)
        # …and a fork's PR ready to precheck, in any repo (§4.5a *Inbox row: fork's PR*, TD-1292)
        rows += fork_pr_rows(repos, sessions, home)
        # …and another login's PR not handed over, in any repo (§4.5a *Inbox row: another login's PR*, TD-3151)
        rows += login_pr_rows(repos, sessions, home)
        # …and an account whose CI never starts (§4.5a *Inbox row: CI not starting*, TD-687)
        rows += ci_not_run_rows(got.get("ci_spells"))
        # …and a host's temporary space low (§4.5a *Inbox row: temporary space low*, TD-2083)
        rows += disk_low_rows(got.get("disk_low"))
        # …and the director's proposal of the person's preferences (§4.5a *Inbox row: preferences proposed*, TD-663)
        rows += prefs_rows(got.get("prefs"))
        # …and a host's memory or swap low (§4.5a *Inbox row: memory low*, TD-2136)
        rows += memory_low_rows(got.get("memory_low"))
        # …and a host's processes left behind by finished sessions
        # (§4.5a *Inbox row: processes left behind*, TD-2137)
        rows += left_behind_rows(got.get("left_behind"))
        # …and a host where the home's own starts have waited for room
        # (§4.5a *Inbox row: waiting for room*, TD-2887)
        rows += room_wait_rows(got.get("room_waits"))
        # …and the sessions the machine ended, an incident a row (§4.5a *Inbox row: sessions killed*, TD-2820)
        rows += killed_rows(got.get("killed"), vs)
        # …and stuck work the person is asked to see (§4.5a *Queue card / Inbox: stuck row*, TD-1497)
        rows += stuck_rows(got.get("stuck"), records=sessions)
        return rows

    async def sections_made(
        *,
        sessions: list[dict[str, Any]],
        vs: list[dict[str, Any]],
        info: dict[str, Any] | None,
        strip: dict[str, Any],
        repos: dict[str, Any],
        entries: list[dict[str, Any]],
        handed: Any,
        id_info: dict[str, Any],
        agent_down: bool,
        stops: list[str] | None,
    ) -> dict[str, Any] | None:
        """The Inbox's sections made from this load's `inbox`, where the kept rows are not read (§4.5 *The Sessions
        page's own time*); None with nothing to make them from."""
        boards = [] if agent_down else (await board_items())[0]
        promos = [] if agent_down else await home_rows(info, sessions, strip, repos, vs)
        h.needs_cache["rows"] = []  # the host agent down, or nothing waiting: no *asked you* line (TD-354)
        if not (entries or handed or vs or boards or promos):
            return None
        # a recommendation drawn under a ledger row is no FYI of its own, as on the Inbox (TD-3622)
        recommended: Collection[str] = ()
        if any(e.get("shows") == "recommend" for e in entries):
            recommended = (await h.ledger_view(sessions, entries, handed)).get("recommended") or ()
        cards, roots = await h.queue_cards(), await h.repo_roots()
        with timing.step("rows"):
            secs = inbox_sections(
                entries,
                states=state_rows(
                    vs,
                    host_alarms=alarm_view(id_info.get("alarms")),
                    host=str(id_info.get("host") or host_name()),
                    identity_mode=str(id_info.get("mode") or ""),
                )
                + promos,
                boards=boards,
                fleet=sessions,
                handed=handed_rows(handed, {s.get("id"): s for s in sessions}, datetime.now(UTC)),
                cards=cards,
                roots=roots,
                recommended=recommended,
                stops=stops,
            )
        h.needs_cache["rows"] = secs["needs"]
        return secs

    @app.get("/", response_class=HTMLResponse)
    async def org(request: Request):
        # An unreachable agent still gets a page: the banner + Retry are the recovery path
        # (design §4.5 unreachable hosts), never a bare 503.
        repos_omit(REPOS_OMIT_PAGE)
        got, taken_repos, taken_doing = await asked_together(request)
        asked = got["inbox"]
        waits, answer = ({}, asked) if isinstance(asked, BaseException) else asked
        first, agent_down, refused = decided(request, got, answer)
        sessions: list[dict[str, Any]] = [] if agent_down else got["list"]
        usage: dict[str, Any] = got["usage"] if first > 1 else {}
        info: dict[str, Any] | None = got["host"] if first > 2 else None
        if first > 1:
            if not isinstance(got["gate"], BaseException):  # an agent before TD-100 slice 1 has no `gate`: no lines
                with contextlib.suppress(Exception):
                    usage = with_lines(usage, got["gate"])
            usage = usage_accounts(usage, got["list"])  # one chip per account (§4.5a, TD-122)
        mail: dict[str, Any] = answer if first == len(DECIDING) else {}
        entries: list[dict[str, Any]] = mail.get("entries") or []
        handed: Any = mail.get("handed") or ()
        repos, doing = ({}, {}) if agent_down else readings_of(got, taken_repos, taken_doing)
        id_info = {} if agent_down else got["identity"]
        icons = await role_icons(sessions)
        seats = await seats_of(sessions)
        strip = teams_view(sessions)
        flows: dict[str, Any] = {}
        if not agent_down:
            # the teams' flows before the cards: a member's flow mark reads them (`cards.flow_mark`)
            with timing.step("flows"):
                flows = await flow_views(sessions)
        projects = list((await h.defs()).projects.values())
        spend = {} if agent_down else await h.team_spend()
        build = None if agent_down else await chip_build(call, info)
        # the Inbox's numbers and the *asked you* lines from the kept rows, so no `queue` is asked, no board read and no
        # section made; with no rows kept, under the banner or with the mail refused, made from this load's `inbox`
        kept: dict[str, Any] | None = None
        if not (agent_down or refused or _who_ctx(request)["who_note"]):
            with timing.step("rows"):
                kept = await h.kept_sections()

        def card_views() -> list[dict[str, Any]]:
            return sorted(
                (view(s, sessions, icons=icons, seats=seats, repos=repos, waits=waits) for s in sessions),
                key=card_order,
            )

        def views_read() -> list[dict[str, Any]]:
            with reading_mod.one_reading(), timing.step("groups"):
                return card_views()

        vs: list[dict[str, Any]] | None = None
        secs = kept
        if kept is None:
            vs = await asyncio.to_thread(views_read)
            secs = await sections_made(
                sessions=sessions,
                vs=vs,
                info=info,
                strip=strip,
                repos=repos,
                entries=entries,
                handed=handed,
                id_info=id_info,
                agent_down=agent_down,
                stops=mail.get("stops"),
            )
        # the rollup's *in the Inbox* is the Inbox tab's number (TD-932); *m overdue* still counts both homes
        tabs = (
            tab_counts(secs)
            if secs
            else dict.fromkeys(("person_needs", "person_alerts_n", "person_queue_n", "person_fyi"), 0)
        )
        needs = secs["needs"] if secs else []
        overdue = secs["overdue_n"] if secs else 0

        def draw() -> Response:
            # the page's own work as one call off the loop, as one reading (§4.5 *The Sessions page's own time*)
            with reading_mod.one_reading():
                with timing.step("groups"):
                    cards_drawn = card_views() if vs is None else vs
                    # the needs-you badge is the same predicate the Inbox rows are (review of PR #251): a record the
                    # Sessions page counts and the Inbox did not list was the two pages disagreeing in public
                    counts = {"needs-you": sum(1 for v in cards_drawn if state_kind(v) in NEEDS_YOU_ROWS)}
                    counts.update({k: sum(1 for v in cards_drawn if v["state"] == k) for k in ("limited", "stalled?")})
                    # project → repo → team (§4.9 *The Sessions page*, TD-725), from the team groups
                    layout = org_layout(
                        team_groups(
                            cards_drawn,
                            strip["teams"],
                            repos,
                            doing,
                            flows,
                            {} if agent_down else (info or {}).get("balance"),
                            needs,
                            spend,
                            team_marks=None if agent_down else (info or {}).get("team_marks"),
                        ),
                        repos,
                        projects,
                        cards_drawn,
                    )
                    # the layout's items, the rows in the page's order (TD-1204); the flat page's sessions are
                    # `sessions`
                    ro = rollup(layout, cards_drawn)
                    context = {
                        "sessions": cards_drawn,
                        "groups": layout,
                        "strip": strip,
                        "counts": counts,
                        "host": host_name(),
                        "active": "Sessions",
                        "agent_down": agent_down,
                        "volatile": hosts.local_host().volatile,
                        "usage": usage,
                        "person_needs": tabs["person_needs"],
                        "person_queue_n": tabs["person_queue_n"],
                        "person_alerts_n": tabs["person_alerts_n"],
                        "person_overdue": overdue,
                        "person_fyi": tabs["person_fyi"],
                        "node_banner": node_banner(info),
                        "host_rows": host_down_rows(cards_drawn),  # §4.2 *`unreachable` is a host's* (TD-2972)
                        "build_chip": build,
                        "identity_note": identity_note(id_info),
                        "restart_note": "" if agent_down else restart_note(info, id_info),
                        "editor_note": uiconf.open_in().error,
                        "migrate_note": uiconf.migrate_note(),
                    }
                with timing.step("render"):
                    numbers = {k: context[k] for k in ("person_needs", "person_overdue")}
                    context.update(load_parts(layout, cards_drawn, ro, numbers))
                return templates.TemplateResponse(request, "org.html", context)

        return await asyncio.to_thread(draw)

    SIZE_READ_WAIT = 2.0  # seconds the Repo page waits on its size line (TD-3676)
    SHOT_READ_WAIT = 10.0  # seconds one image from another host may take (TD-300): a hung node is a 404

    @app.get("/repo/{name}/shot/{shot}")
    async def repo_shot(name: str, shot: str, host: str = "", at: str = "", ref: str = ""):
        """A look's screenshot (design §4.5a **Inbox row: a look**, §4.10 *A look's shots are the pushed
        commit's*; TD-292 slice 3, TD-1307): one `.png` of `docs/mockups/reviews/` of a registered repo,
        the first of the look's commit `at` (while an origin ref contains it), its branch `ref` and
        `origin/<default>` that holds it, and nothing else — any other name, repo or file is a 404, and
        so is a non-empty `at` or `ref` that does not match; an empty `ref` is no branch step, and a
        lone `ref` is ignored. Never fetches: it reads what the checkout holds. `host` names the host
        whose registry holds the repo when it is not this one, and the image is read there
        (`host_shot`, TD-300); asked with `at`, a reply that does not echo it is a 404. A commit's file
        is cached five minutes; a branch's or the default's can change under the same address."""
        if (at and clean_shots_at(at) is None) or (ref and clean_shots_ref(ref) is None):
            raise HTTPException(404, "no such screenshot")
        ref = ref if at else ""
        data: bytes | None = None
        src = ""
        if host and host != host_name():
            if SHOT_NAME.fullmatch(shot):
                # unreachable, refused, slow past `SHOT_READ_WAIT`, or bad base64: a 404
                with contextlib.suppress(HTTPException, ValueError, TimeoutError):
                    got = await asyncio.wait_for(
                        call("host_shot", host=host, repo=name, name=shot, at=at, ref=ref), SHOT_READ_WAIT
                    )
                    got = got if isinstance(got, dict) else {}
                    if not at or got.get("at") == at:
                        data = base64.b64decode(str(got.get("png") or "")) or None
                        src = str(got.get("from") or "default")
        else:
            root = shot_root(name)
            if root is not None:
                data, src = await asyncio.to_thread(shot_read_from, root, shot, at, ref)
        if data is None:
            raise HTTPException(404, "no such screenshot")
        cache = "private, max-age=300" if src == "commit" else "private, no-cache"
        return Response(data, media_type="image/png", headers={"Cache-Control": cache})

    @app.get("/repo/{name}", response_class=HTMLResponse)
    async def repo_page(request: Request, name: str, part: str = ""):  # noqa: C901 — TD-3732
        """The **Repo** page (design §4.5 screen 11, TD-176 slice 5, TD-740): the repo's group of the Org,
        expanded — its line with the Repo facet, every servicing team's whole card and its no-team
        strip, by the Org's own layout and partials (`repo_items`) — then the lists behind the
        numbers: Open PRs, Technical debt, Recently completed, Waiting on you, Doing. A registered repo
        no team services has a page too, its line alone above the lists. `part=1` is the page's own
        refresh: the lists without the chrome or the cards, which the Org's deltas keep. A folded list goes
        to its fold and Recently completed to its window (`win`, *day*), the rest by `part=1` with `win` and
        `open`, the lists unfolded and an anchor's id (§4.5 *Page loads*: *only what is shown*, TD-882)."""
        repos_omit(REPOS_OMIT_PAGE)
        now = datetime.now(UTC)
        # the repo's number in the kept rows, taken before the rows are: a build kept after it is read again (TD-4775)
        rows_rev = h.rows.repo_revs.get(name, 0)
        # the boxes a re-read's page holds as the server drew them, left out where unmoved (TD-4775)
        have = inbox_boxes.held_digests(request.query_params.get("have", "")) if part else {}
        # the repo readings and the Doing log as the live events run holds them, both or neither, and only a run that
        # holds this repo (§4.5 *The Repo page's own time*, TD-4774)
        taken_repos, taken_doing = from_run(_ROWS_AT.get())
        if taken_repos is None or taken_doing is None or repo_named_root(taken_repos, name) is None:
            taken_repos = taken_doing = None
        # the kept pair (TD-4704), shared and never to be written: the lists' kept part, For you's rows, the board's
        # rows and the `queue` reading; where it does not stand, the cards are read from `queue` and drawn with the rows
        # …and with no pair yet, the rows as `kept` waits for them: before a first build the page waits as it did
        with timing.step("rows"):
            pair = await h.pair()
            rows = pair.got if pair is not None else await h.kept()
        rows = None if rows is None or rows.get("loading") else rows
        ask_queue = pair is None or not pair.stands or pair.queue is None

        def org_files() -> orgmod.Org:
            with timing.step("files"):  # the org file and every registered repo's `teams:` (TD-893)
                return org_here()[0]

        async def size_read() -> dict[str, Any] | None:
            # an origin slow to answer costs the line, never the page (§4.5 *Page loads*)
            try:
                return await asyncio.wait_for(call("repo_size", repo=name), SIZE_READ_WAIT)
            except (HTTPException, ValueError, TimeoutError) as e:
                log.warning("the code's size of %s could not be read: %s", name, e)
                return None

        # every read that waits on no other, asked at once; every answer is waited for before any is acted on, a
        # refusal among them (the banner of a refused read's page is this load's `whoami`'s)
        asks: dict[str, Awaitable[Any]] = {
            "who": h.read_who(request),
            "list": call("list"),
            "host": call("host"),
            "waits": h.person_waits(),  # *waiting* (§4.2, TD-428)
            "org": asyncio.to_thread(org_files),
            "defs": h.defs(),
            "spend": h.team_spend(),
            "failed": h.failed_ops(),
            "sized": size_read(),
        }
        if getattr(request.state, "settings_due", False):
            asks["settings"] = h.read_settings()
        if not part:  # the top bar's chip, handed to it below
            asks["usage"], asks["gate"] = call("usage"), call("gate")
        if ask_queue:
            asks["queue"] = call("queue", omit=["completed"])
        if taken_repos is None:
            asks["repos"] = h.repos()
            asks["doing"] = call("doing_log")
        with timing.step("people"):  # the cards' gathers, their RPCs within them
            got = dict(zip(asks, await asyncio.gather(*asks.values(), return_exceptions=True), strict=True))
            for k in ("list", "waits", "org", "defs", "spend", "failed"):
                if isinstance(got[k], BaseException):
                    raise got[k]  # the fleet and what never refuses fail the page
            sessions, waits, org = got["list"], got["waits"], got["org"]
            # an older agent or a node's link down: the headers lose their notes, and the kind lists stand
            info: dict[str, Any] = {} if isinstance(got["host"], BaseException) else dict(got["host"])
            if taken_repos is None:  # a read of the two that failed reads as none
                repos = {} if isinstance(got["repos"], BaseException) else got["repos"]
                doing = {} if isinstance(got["doing"], BaseException) else got["doing"]
            else:
                repos, doing = taken_repos, taken_doing
            entryid.learn(repos)
            if (memo := _REPOS_MEMO.get()) is not None:  # the load's one reading of the repos, whoever reads next
                memo.update(got=repos, at=time.monotonic())
            root_key = repo_named_root(repos, name)
            r = repos.get(root_key) if root_key is not None else None
            if r is None:
                raise HTTPException(404, f"no registered repo is named {name!r} — ao repo --all lists them")
            # before a first build, or for a repo the build has not read, the page derives its rows (today's road)
            lists_base = ((rows.get("lists") or {}).get(str(root_key))) if rows is not None else None
            mine = (((rows or {}).get("people") or {}).get(PERSON) or {}) if lists_base is not None else {}
            fy_kept = mine.get("ledger")
            # the person inbox, read only where For you has a row and is derived here: a held entry whose question the
            # person answered reads *answered — waiting on <asker>* (§4.5 screen 11 *For you*, TD-1316)
            led = (r.get("ledger") or {}).get("entries") or ()
            asks_inbox = fy_kept is None and any(isinstance(e, dict) and e.get("for_page") == "for-you" for e in led)
            with timing.step("strip"):
                strip = teams_view(sessions)

            async def board_read() -> tuple[dict[str, Any], str] | None:
                if lists_base is not None:
                    return None  # the kept rows, made into the horizon with the rest, off the loop
                return await board_view()

            async def last_queue() -> Any:  # a pair that stood, but whose build had not read this repo
                if ask_queue or lists_base is not None:
                    return got.get("queue")
                return await call("queue", omit=["completed"])

            async def inbox_read() -> Any:  # a person's read, which marks nothing
                return await call("inbox", id=PERSON) if asks_inbox else None

            # what reads the fleet, and the rows of today's road
            icons, seats, flows, board_got, queue_got, inbox = await asyncio.gather(
                role_icons(sessions),
                seats_of(sessions),
                flow_views(sessions, org),
                board_read(),
                last_queue(),
                inbox_read(),
                return_exceptions=True,
            )
            for x in (icons, seats, flows, board_got):
                if isinstance(x, BaseException):
                    raise x
            spend, failed, sized, defs = got["spend"], got["failed"], got["sized"], got["defs"]
            queue: Mapping[str, Any] | None
            if not isinstance(queue_got, BaseException) and queue_got is not None:
                queue = queue_got
            elif ask_queue or lists_base is None or pair is None:
                queue = None
            else:  # the completed cards are not drawn here, so their ids stay out of the index
                queue = {k: v for k, v in pair.queue.items() if k != "completed"}
            asked_rows = h.asked_rows()

        def made() -> Response:  # noqa: C901 — TD-3732
            # everything from the views to the template, off the loop and as one reading (§4.5 *The Repo page's own
            # time*, TD-4774); nothing here writes into the pair
            # the kept rows hold this repo where today's road read no board
            board = board_got[0] if board_got is not None else horizon_view(*rows["board"])[0]  # type: ignore[index]
            with timing.step("views"):
                vs = [view(s, sessions, icons=icons, seats=seats, repos=repos, waits=waits) for s in sessions]
            with timing.step("groups"):
                # the Org's own groups and layout (§4.9 *The Sessions page*), cut to this repo's items (TD-740)
                groups = team_groups(
                    vs,
                    strip["teams"],
                    repos,
                    doing,
                    flows,
                    info.get("balance"),
                    asked_rows,
                    spend,
                    team_marks=info.get("team_marks"),
                    only=name,
                )
                # no team anywhere (the Org's flat page): the repo's sessions still stand under its line, as a strip
                groups = groups if groups is not None else [{"team": NO_TEAM, "members": vs}]
                items = repo_items(org_layout(groups, repos, defs.projects.values(), vs, now, only=name), name)
            serving = [g for g in items if g["kind"] == "team"]
            here_root = str(Path(str(r.get("root") or "")).resolve())
            named = repo_teams(org, host_name(), uiconf.switched_teams()).get(here_root, "")
            teams = list(dict.fromkeys([*(g["team"] for g in serving), *([named] if named else [])]))
            members = [m for g in serving for m in g["members"]]
            motion = [x for g in serving for x in (g.get("summary") or {}).get("motion") or []]
            facet = next((g.get("facet") for g in items if g["kind"] == "repo"), None)
            # the PR standing from the reading's `pr_orders.reads` (§4.9c *What this replaces*, the first shape's
            # "What is shown", TD-704), a seat named by its record's name, else its id: no seat's mail is read here
            names = {str(s.get("id")): str(s.get("name") or s.get("id")) for s in sessions if s.get("id")}
            with timing.step("prs"):
                standing = pr_standing((r.get("pr_orders") or {}).get("reads"), names, now)
                prs = pr_rows(
                    r,
                    members,
                    standing,
                    now,
                    sessions,
                    [g["members"] for g in serving],
                    str(info.get("home") or hosts.home_name()),
                )
            rel = (r.get("ledger") or {}).get("path") or ""
            ledger_file = str(Path(str(r.get("root") or "")) / rel) if rel else ""
            with timing.step("waiting"):
                # (3) Waiting on you: the Inbox's horizon cut to the repo: due rows, coming up, the fold, the line
                # (TD-220)
                hz = with_standings(horizon_of(board, str(r.get("root") or "")), sessions, now)
                boards = hz["due"]
            with timing.step("stages"):
                # the board's columns are the servicing teams' flows' stages, read off the loop (§4.5 screen 11, TD-903)
                flows_here = repo_board.team_stages(org, teams, str(r.get("root") or ""))
            # the answered questions as the Inbox stamps them (`_owing`: what the person answered); unread, the
            # rows read as before — never the page's failure
            asked: list[dict[str, Any]] = []
            handed: list[dict[str, Any]] = []  # the person's handed asks: the handed cover (TD-1660)
            if isinstance(inbox, dict):
                asked = [e for e in inbox.get("entries") or () if isinstance(e, dict)]
                handed = [e for e in inbox.get("handed") or () if isinstance(e, dict)]
                for e in asked:
                    _owing(e, None, now)
            with timing.step("lists"):  # the kept lists' pass alone (TD-893, TD-3361)
                # the teams' lanes over the ledger and the board's work orders (§4.4 *In a team's lanes*, TD-384)
                lanes = teamrun.repo_lanes(teamrun.lane_entries(r), str(r.get("root") or ""), sessions)
                names = {str(s["id"]): str(s.get("name") or s["id"]) for s in sessions if s.get("id")}
                # read and passed where kept (TD-3244): who holds a row, which lanes take an order, the settle clock
                lists = (
                    ledger_pass(lists_base, motion, lanes, now, names)
                    if lists_base is not None
                    else ledger_lists(r, motion, lanes, now, names)
                )
            # only what is shown (§4.5 *Page loads*, TD-882): the lists unfolded, and an anchor's id not yet sent
            # an entry's id is opened as the ledger spells it, whatever prefix of the repo was typed
            opened = [entryid.as_held(k, name) if entryid.is_id(k) else k
                      for k in str(request.query_params.get("open") or "").split(",") if k]  # fmt: skip
            with timing.step("columns"):  # the board's columns and Doing
                cards = debt_cards(queue, name, lists) if (r.get("ledger") or {}).get("entries") is not None else None
                # the log's own entries: only the rows sent are shaped (§4.5 *The Repo page's own time*)
                drows = repo_doing(serving)
                newest: dict[str, str] = {}
                for d in drows[0]:  # newest first: each doer's first is its newest kept line
                    newest.setdefault(str(d.get("name") or ""), str(d.get("text") or ""))
                # only what is shown (§4.5 *Page loads*, TD-3197): the newest rows and their doers' chips, counts whole
                sent_rows, sent_chips, more = doing_sent(
                    drows[0],
                    doing_chips(drows[0], [g["team"] for g in serving]),
                    opened,
                    {str(m.get("id") or "") for m in members},
                )
                sent_doing = (doing_aged(sent_rows, now), sent_chips, more)
                bd = repo_board.board(
                    cards,
                    lists,
                    flows_here,
                    members,
                    name,
                    opened,
                    newest,
                    [e for e in lists[0]["rows"] if e.get("work_order")] if lists else [],
                )
            with timing.step("foryou"):
                # For you's rows are the Inbox's ledger rows, and a due board line naming one is drawn in its place
                # and not again under Waiting on you (§4.5 screen 11 *For you*)
                if fy_kept is not None:  # the kept rows' own, this repo's group (TD-3244)
                    # copies: a failed press's line is laid on the rows, and the pair is never written
                    fy_groups = [
                        {**g, "rows": [dict(x) for x in g.get("rows") or ()]}
                        for g in fy_kept.get("groups") or ()
                        if g.get("repo") == name
                    ]
                    fy = {**fy_kept, "groups": fy_groups, "n": sum(int(g.get("n") or 0) for g in fy_groups)}
                else:
                    fy = ledger_for_you(
                        {str(r.get("root") or ""): r},
                        sessions,
                        {here_root: named} if named else None,
                        now,
                        asked,
                        repos,
                        handed=handed,
                    )
                # each row's signature and a failed press's line, as the Inbox's ledger rows have them (TD-3193)
                opsmod.lay(ledger_rows(fy), failed)
                # an entry's own held row links its design and the design's synopsis, as on its card (TD-1531, TD-1536)
                fy_index = card_index(queue) if queue else None
                # a For you row an open undecided Decide or Do line of the horizon covers draws as its plain row: the
                # line is its question, drawn once (§4.5 screen 11 *For you*, TD-1380); every repo's entries, so a
                # cross-repo id is tested as on the Queue
                fy_entries = fy.get("entries")
                fy_asks = [
                    b
                    for b in [*boards, *(hz.get("ahead") or [])]
                    if not b.get("decided") and want_of(b, "needs") in ("decide", "do")
                ]
                fy_covered = {q.removeprefix(f"{name}#") for b in fy_asks for q in covered(b, fy_entries)}
                repo_board.uncover(bd["foryou"], fy_covered)
                fy_rows = {
                    str(x.get("id") or ""): {**x, **design_link(x, fy_index)}
                    for x in ledger_rows(fy)
                    if not x.get("unnumbered") and str(x.get("id") or "") not in fy_covered
                }
                # entries with no number yet have no id and no card, so the board takes their rows as they are
                repo_board.add_loose(bd["foryou"], [x for x in ledger_rows(fy) if x.get("unnumbered")])
                fy_ids = {str(x["id"]) for g in bd["foryou"]["groups"] for x in g["rows"]} | {
                    str(x["id"]) for x in bd["foryou"]["claimed"]
                }
            with timing.step("waiting"):
                # a line not yet due that the horizon draws is placed too, with its due words (TD-1362): drawn under
                # *Not due yet* as well, it put the entry's own **Lift the hold** / **Answer…** beside its question
                # …at the first For you row it covers, in `covered`'s order, with its *holds* line (TD-1380); a line
                # placed nowhere draws the same line where it is drawn
                fy_boards: dict[str, list[dict[str, Any]]] = {}

                def fy_holds(b: dict[str, Any], home: str = "") -> dict[str, Any]:
                    cov = covered(b, fy_entries)
                    # a line covering only members asked early is drawn early in their place, as the Queue and the Inbox
                    # draw it (§4.4 *A question whose entry only waits is asked early*, TD-2172, TD-2185)
                    early = line_early(b, fy_entries)
                    marks = {"early": True, "early_line": early} if early else {}
                    return {**b, "covers": cov, **line_holds(b, cov, home, fy_entries, None), **marks}

                for sec, lines in (("needs", boards), ("coming", hz.get("ahead") or [])):
                    for b in lines:
                        # a ref to another repo stays qualified and matches no For you row
                        hits = (q.removeprefix(f"{name}#") for q in covered(b, fy_entries))
                        if hit := next((i for i in hits if i in fy_ids), None):
                            fy_boards.setdefault(hit, []).append({**fy_holds(b, f"{name}#{hit}"), "fy_section": sec})
                placed = {str(b.get("id")) for bs in fy_boards.values() for b in bs}
                boards = [fy_holds(b) for b in boards if str(b.get("id")) not in placed]
                if hz.get("ahead"):
                    hz = {**hz, "ahead": [fy_holds(b) for b in hz["ahead"] if str(b.get("id")) not in placed]}
                # only what is shown (§4.5 screen 11 *Waiting on you*, TD-3362): placed whole above, then Waiting's own
                # rows cut to its first ten and the fold's left out, each count whole; `open=waiting` sends it whole
                boards, hz = waiting_sent(boards, hz, opened)
            with timing.step("completed"):
                # (3) Recently completed: the window's closed entries and the PRs that closed them (TD-604)
                completed = completed_rows(r, sessions, now, info.get("promotes"))
            with timing.step("notes"):
                # under the lanes line, *needs a team* and each stale-team note (§4.4 *An entry names its team*,
                # TD-764): after the cut-over a definition is a team settings.yml holds for the repo, by name (§4.4 *A
                # stale team*, TD-2604), started or not
                notes = team_notes(
                    r,
                    with_listed(
                        stale_defs(org, r, host_name(), teamstore.first_shape_off()),
                        ((info.get("homes") or {}).get(str(r.get("name") or "")) or {}).get("teams") or (),
                    ),
                    sessions,
                )
            ctx = {
                "r": r,
                "name": name,
                "groups": items,  # the Org's items, drawn by its partials (TD-740)
                "facet": facet,
                "teams": teams,
                "prs": prs,
                "lists": lists,
                # the board: For you, the flows' worker stages, Review, Merged (§4.5 screen 11, TD-903)
                "bd": bd,
                "fy_rows": fy_rows,
                "fy_boards": fy_boards,
                "board_teams": len(teams),
                "completed": completed,
                # the count line's lanes line, once per team servicing the repo (§4.4 *In a team's lanes*, TD-361)
                "lanes": [
                    ln
                    for team, got in lanes.items()
                    if (ln := lanes_line(team, got, (r.get("ledger") or {}).get("by_kind") or {}, entries_by_id(r)))
                ],
                "team_notes": notes,
                "boards": boards,
                "horizon": hz,
                **dict(zip(("doing", "chips", "doing_more"), sent_doing, strict=True)),
                "doer_w": drows[1],
                # a file link (§4.6, TD-689): the file form with `:1`, the repo's checkout opened first; a v2
                # directory's is the folder form with no line, one launch (§4.5a *Open ledger*, TD-1146)
                "ledger_editor": ledger_link(ledger_file) if ledger_file else None,
                # the seams the repo leaves unset, and a ledger that is not there (§4.5a, TD-591)
                "seams": missing_seams(r),
                "size_line": size_line(sized),
                "homes_band": homes_band(r, now),
                "host": host_name(),
                "active": "Repos",
                "part": bool(part),  # the re-read carries the title line and the seams, swapped in place
                "rows_rev": rows_rev,
            }
            # only what is shown (§4.5 *Page loads*, TD-882): the counts read the lists whole first
            ctx["win"] = send_folds(lists, completed, repo_window(request.query_params), opened)
            if not part:  # the page's top bar, from the reads above; the part is the page's body alone
                # read once: a refused `usage` is no chip, a refused `gate` no lines
                usage, gate = got["usage"], got["gate"]
                ctx["usage"] = (
                    {}
                    if isinstance(usage, BaseException)
                    else usage_chip_of(sessions, usage, {} if isinstance(gate, BaseException) else gate)
                )
                ctx["build_chip"] = build_read
            if not part:
                with timing.step("render"):
                    ctx.update(load_parts(items))
                    ctx["items"] = with_size_line(ctx["items"], ctx["size_line"])
            drawn = templates.TemplateResponse(request, "repo_part.html" if part else "repo.html", ctx)
            with timing.step("boxes"):
                return HTMLResponse(repo_boxes.boxed(bytes(drawn.body).decode(), have), drawn.status_code)

        # the top bar's chip reads the home only where `host` did not answer
        build_read = None if part else await chip_build(call, info or None)

        def made_as_one() -> Response:
            with reading_mod.one_reading():
                return made()

        return await asyncio.to_thread(made_as_one)

    @app.get("/focus/{sid}", response_class=HTMLResponse)
    async def focus(request: Request, sid: str, window: str = ""):
        repos_omit(REPOS_OMIT_PAGE)
        try:
            # loading the page is not the look (§4.2 *Unseen*, TD-1228): the page sends `seen` once it is visible
            s = await call("get", id=sid)
        except HTTPException as e:
            if e.status_code == 503:
                return RedirectResponse("/", status_code=303)  # the Org shows the down banner
            raise
        known = True
        try:
            fleet = await call("list")
        except HTTPException:  # the record we already have still renders; membership just empties
            fleet, known = [s], False  # …and Ready to close says it does not know, rather than pass
        repos = (await repo_facts())[0]  # the PR's mark on the report line (TD-193)
        waits = await h.person_waits()
        v = view(
            s,
            fleet,
            fleet_known=known,
            icons=await role_icons([s]),
            seats=await seats_of([s]),
            repos=repos,
            waits=waits,  # the header's *waiting* chip (§4.5a, TD-274)
        )
        # §4.5a *Git card: changed files* (TD-628): the porcelain's paths are relative to the worktree's top
        # level, the directory or above it — read here, where the links are drawn (a record on this host)
        here = v.get("editor") and v.get("host") == host_name() and v.get("dir")
        v["git_root"] = await asyncio.to_thread(gitinfo.toplevel, Path(str(v["dir"]))) if here else ""
        # §4.5a *Focus side panel, Session card: run log* (TD-3185): the name's link, or its text's reason. The file is
        # looked for here, as the page loads, and never in `view`, which every push runs
        if log := v.get("run_log"):
            there = v.get("host") == host_name() and await asyncio.to_thread(os.path.isfile, log)
            v["run_log_name"] = run_log_name(log, str(v.get("host") or ""), there)
        # §4.5a *Focus: a login's tools shell* (TD-3822): what to press, then that it worked; the page asks again
        tools_shell = None
        if naming.is_tools(sid):
            with contextlib.suppress(HTTPException):  # a read that fails draws no line: the terminal still works
                tools_shell = tools_shell_line(await call("tools"), sid)
        # §4.5 *Saved prompts* (TD-3248): only the pinned rows' bodies go into the page, on an agent record alone
        pinned, saved_count = await asyncio.to_thread(saved_prompts.pinned) if v["agent"] else ([], 0)
        return templates.TemplateResponse(
            request,
            "focus.html",
            {
                "s": v,
                # §4.5a **Reports**: the session's repo's PR marks, the page's first load of the per-repo
                # map the `repos` push keeps (§4.4 *Per-session views*, TD-617)
                "pr_marks": {v["pr_repo"]: repo_pr_marks(v["pr_repo"], repos[v["pr_repo"]])} if v["pr_repo"] else {},
                "host": host_name(),
                "active": "Sessions",
                "usage": await chip_usage(call, fleet if known else None),
                "build_chip": await chip_build(call),
                # design §4.5a **Pop out** (TD-046): the same Focus, without the nav and the top bar
                "popped": window == "1",
                # §4.5a **Reports** (TD-150): the base a claim in review's PR number links from
                "pr_base": await asyncio.to_thread(reviewmod.repo_web, s.get("repo") or s.get("dir")),
                # §4.5a *Focus composer* **pinned prompts** (§4.5 *Saved prompts*, TD-3248): the person's pinned
                # saved prompts, on every agent record whatever its mode, so a Take over draws them with the
                # composer; the count is the Saved tab's (TD-3249). Read here, never per delta
                "pinned": pinned,
                "saved_count": saved_count,
                "tools_shell": tools_shell,
                # §4.5a *Focus: copy on select* (TD-174): the person's, from `settings.yml`
                "copy_on_select": uiconf.copy_on_select(),
                # §4.5a *Focus composer* **the bar** (TD-500): folded to one bar under the terminal, or open
                "composer": uiconf.composer(),
                # §4.5a *Focus side panel, Session card* **rounds** line (TD-191): display only
                "rounds": rounds_lines(s, await _rounds_tail(call, s)),
                # §4.5a *the switcher* and *the strip*'s ▲ n (TD-1299): every record, for the phone's screen
                "switch_rows": phone.switch_rows(fleet, sid, waits),
            },
        )

    @app.get("/transcript/{sid}", response_class=HTMLResponse)
    async def transcript(request: Request, sid: str, before: int | None = None, part: str = "", run: str = ""):
        """Screen 9, **Transcript** (design §4.5, §4.5a *Transcript*, TD-166): the record's tool
        transcript through the `transcript` RPC on the record's host — a read, gated by nobody (§9
        invariant 11), which never marks the session seen. `part=1` with `before` is *earlier
        turns*: the twenty before the first shown, as the fragment the page puts above them.

        **An ended run** (§4.5 screen 9, TD-2680): answered *no session* by `get`, the page asks `transcript` by the
        id, which reads the id's newest ended run; opened with `?run=<from>` it asks with that `run` whatever `get`
        says, and its fragment carries the same `run`. With an `ended_run` in the reply its head is the reply's."""
        kw = {"run": run} if run else {}
        if part:
            try:
                t = await call("transcript", id=sid, before=before, turns=TRANSCRIPT_TURNS, **kw)
            except HTTPException as e:
                return HTMLResponse(f'<p class="note">{html.escape(str(e.detail))}</p>', status_code=e.status_code)
            return templates.TemplateResponse(request, "transcript_turns.html", {"t": transcript_view(t)})
        s: dict[str, Any] | None = None
        try:
            s = await call("get", id=sid)
        except HTTPException as e:
            if e.status_code == 503:
                return RedirectResponse("/", status_code=303)  # the Org shows the down banner
            if not (run or str(e.detail).startswith("no session")):
                raise
        t, error, got = None, "", {}
        try:
            got = await call("transcript", id=sid, before=before, turns=TRANSCRIPT_TURNS, **kw)
            t = transcript_view(got)
        except HTTPException as e:  # no tool session id, no file on its host: the page says which
            if s is None and not run:
                raise  # no record: the RPC's own refusal, *no session <id>* where no run is kept either
            error = str(e.detail)
        if run or isinstance(got.get("ended_run"), dict):
            return templates.TemplateResponse(
                request,
                "transcript.html",
                {
                    "s": ended_run_head(sid, got.get("ended_run") or {"from": run}, host_name()),
                    "ended": True,
                    "t": t,
                    "error": error,
                    "editor": transcript_editor(t["path"], ended_run_here(sid, host_name())) if t else None,
                    "paths": None,  # a turn's paths are plain text: the paths read answers only for a record (§4.6)
                    "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "host": host_name(),
                    "active": "Sessions",
                    "usage": await chip_usage(call),
                    "build_chip": await chip_build(call),
                },
            )
        assert s is not None  # no record answered `get` only where an ended run is drawn above
        v = view(s)
        here = v["host"] == host_name()
        editor = transcript_editor(t["path"], here) if t else None
        return templates.TemplateResponse(
            request,
            "transcript.html",
            {
                "s": v,
                "t": t,
                "error": error,
                "editor": editor,
                # a path in a turn is a link where **VS Code** is drawn, and absent with it (§4.6, TD-691)
                "paths": transcript_paths(
                    str(v.get("dir") or ""), str(s.get("cwd_root") or ""), str((s.get("git") or {}).get("top") or "")
                )
                if editor
                else None,
                "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "host": host_name(),
                "active": "Sessions",
                "usage": await chip_usage(call),
                "build_chip": await chip_build(call),
            },
        )


async def _rounds_tail(call: Callable[..., Any], s: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The session's last two round-log lines (design §4.8, TD-191), or None when the host agent
    cannot say (an older one, a node out of reach): the line is then left out, never *no round log*."""
    try:
        got = await call("log_tail", id=s["id"], n=2)
    except HTTPException:
        return None
    return got if isinstance(got, list) else None


def rounds_lines(s: dict[str, Any], entries: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """The Session card's **rounds** line (design §4.5a, TD-191): the last two lines with their
    stamps, each marked *from an earlier run* when it is older than this record's start; `[]` is
    *no round log*, None is no line at all. Text a session wrote is only text (TD-071)."""
    if entries is None:
        return None
    start = str(s.get("created") or "")[:16] + "Z"  # the stamps are to the minute
    return {
        "lines": [
            {
                "at": str(e.get("at") or ""),
                "text": str(e.get("text") or ""),
                "earlier": bool(start != "Z" and str(e.get("at") or "") < start),
            }
            for e in entries
            if isinstance(e, dict)
        ]
    }


# The Profile pick's *shell (no agent)* (design §4.5a New session **the form**, TD-284): a
# value, not a profile — a shell is the one adapter with no profile, and no profile is named so.
SHELL_PICK = ":shell"


def profile_adapter(profile: str) -> str:
    """The adapter a New session form's pick starts (§4.5a New session **the form**): the named profile's,
    else the default profile's, else Claude Code's — every profile names its adapter, so the form asks
    for the tool once. A name `profiles.yml` does not hold is the create's to refuse, not this."""
    try:
        profs, default = profiles_mod.load()
    except ValueError:
        return profiles_mod.DEFAULT_ADAPTER
    p = profs.get(profile) or profs.get(default)
    return p.adapter if p else profiles_mod.DEFAULT_ADAPTER


def tool_profile(profs: Mapping[str, profiles_mod.Profile], default: str, adapter: str) -> str:
    """The profile a prefill with a tool and no profile lands on (TD-284 slice 2): none when the
    default profile's tool is that one, or for a shell; else the first profile of that tool, so a
    Resume with changes… of a record with no profile does not quietly start another tool."""
    if not adapter or adapter == "shell" or (profs.get(default) and profs[default].adapter == adapter):
        return ""
    return next((k for k, p in profs.items() if p.adapter == adapter), "")


def own_setup_note(own: Any) -> str:
    """The note under the Login pick for a login whose folder is not its tool's default one (§4.9e *A session the person
    starts*, TD-3418), from the `tools` read's `own_setup`, the adapter's word; empty for any other."""
    if not isinstance(own, Mapping):
        return ""
    file = own.get("instructions")
    return f"this login has its own setup: your usual settings{f' and {file}' if file else ''} are not loaded"


def login_options(read: Mapping[str, Any] | None, last: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The **Login** pick's choices after the cut-over (§4.5a New session **the form**, §4.9e *A session the person
    starts*, TD-2068): each login of a host's `tools` read, the home's own or a node's last report (TD-2769), as
    `<tool>:<name> · <account>`, with the model families its account offers, narrowed by its pin. The login on
    `last_login`'s newest line comes first — the login last used for any tool, since the form has no tool pick — and the
    rest keep the read's order."""
    opts: list[dict[str, Any]] = []
    for card in (read or {}).get("tools") or ():
        tool = str(card.get("adapter") or "")
        accounts = {str(a.get("key")): a for a in card.get("accounts") or ()}
        for lg in card.get("logins") or ():
            acct = accounts.get(str(lg.get("account"))) or {}
            families = [str(f) for f in ((acct.get("models") or {}).get("families") or ())]
            pin = lg.get("pin")
            opts.append(
                {
                    "key": f"{tool}:{lg.get('name')}",
                    "name": str(lg.get("name")),
                    "account": str(acct.get("label") or lg.get("account") or "no account"),
                    "models": [f for f in families if f == pin] if pin else families,
                    "own": own_setup_note(lg.get("own_setup")),
                }
            )
    newest = next((str(v) for v in (last or {}).values()), None)
    return sorted(opts, key=lambda o: o["key"] != newest)


def login_prefill(
    opts: list[dict[str, Any]], login: str, profile: str, adapter: str = "", last: Mapping[str, Any] | None = None
) -> str:
    """The Login pick's choice on a form filled in (Resume with changes…, §4.5a): the `login` asked for, else the
    login a record's `profile` names — its key, or its bare name where one login has it (§4.9e *A record's
    `profile`*) — else the newest login of the record's tool, `last_login`'s line for that tool where it names one
    of the choices, else that tool's first, so a Resume never lands on another tool's login (TD-2291), else the
    first choice, the login last used; empty where there is none."""
    keys = [o["key"] for o in opts]
    for want in (login, profile):
        if want in keys:
            return want
        bare = [o["key"] for o in opts if want and o["name"] == want]
        if len(bare) == 1:
            return bare[0]
    newest = str((last or {}).get(adapter) or "") if adapter else ""
    if newest in keys and newest.rpartition(":")[0] == adapter:
        return newest
    return next((k for k in keys if k.rpartition(":")[0] == adapter), keys[0] if keys else "")


def form_login(login: str, model: str, adapter: str, on_login: bool) -> dict[str, Any]:
    """The form's launch on a login (§4.9e *A session the person starts*, TD-2068), as `ao new --login` reads it:
    after the cut-over the Login pick's `<tool>:<name>` and the optional Model, the login's tool the adapter;
    before it neither is taken, and a shell takes neither. Refusals are the create's words, a 400."""
    login, model = login.strip(), model.strip()
    if adapter == "shell":
        if login or model:
            raise HTTPException(400, "a shell takes no login and no model (design §4.9e)")
        return {}
    if not on_login:
        if login or model:
            raise HTTPException(400, "a login and a model are for after the switch-over: pick a profile (design §4.9e)")
        return {}
    tool, _, name = login.rpartition(":")
    if not tool or not name:
        raise HTTPException(
            400, f"a login is <tool>:<name>, not {login!r} (design §4.9e)" if login else "name a login (design §4.9e)"
        )
    return {"login": login, "adapter": tool, **({"seat_model": model} if model else {})}


async def chip_build(call: Any, info: Any = None) -> dict[str, str] | None:
    """The top bar's **build** chip on every page (§4.5a, TD-539): `build_chip` over `info`, the
    page's own `host` answer, read here when it holds none. Any failure is no chip, never a page
    that fails: the chip is display only."""
    try:
        return await asyncio.to_thread(build_chip, info if info is not None else await call("host"))
    except Exception:  # noqa: BLE001
        return None


def usage_chip_of(sessions: Any, usage: Any, gate: Any) -> dict[str, Any]:
    """`chip_usage` over readings already had, for a page made off the loop (TD-4774): any failure is no chip."""
    try:
        with contextlib.suppress(Exception):
            usage = with_lines(usage, gate)
        return usage_accounts(usage, sessions)
    except Exception:  # noqa: BLE001 — the chip is display only
        return {}


async def chip_usage(call: Any, sessions: Any = None, usage: Any = None, gate: Any = None) -> dict[str, Any]:
    """The top bar's **usage** chip on every page (§4.5a *Sessions top bar* **usage** chip, TD-287): the
    Org's reading — the accounts' windows, the gate's lines, one chip per account a live session's
    profile names. A page that already read `usage` and `gate` hands them over, and they are not read
    again (TD-884). Any failure is no chip, never a page that fails: the chip is display only."""
    try:
        if sessions is None:
            sessions = await call("list")
        if usage is None:
            usage = await call("usage")
        with contextlib.suppress(Exception):  # an agent before TD-100 slice 1 has no `gate`: no lines
            usage = with_lines(usage, gate if gate is not None else await call("gate"))
        return usage_accounts(usage, sessions)
    except Exception:
        return {}


async def page_chips(call: Any, sessions: Any = None) -> tuple[dict[str, Any], dict[str, str] | None]:
    """The top bar's usage and build chips, their reads asked at once (§4.5 *The Inbox's own time*, TD-4769,
    TD-4817). `sessions` are the records kept with the rows (`Readings.kept_records`), whose names the usage chip's
    hover lists; with none kept `list` is asked for them. A read that fails is that chip's absence, as `chip_usage`
    and `chip_build` have it."""
    asks = ["usage", "gate", "host", *(["list"] if sessions is None else [])]
    got = await asyncio.gather(*(call(m) for m in asks), return_exceptions=True)
    said = {m: None if isinstance(x, BaseException) else x for m, x in zip(asks, got, strict=True)}
    usage, gate, info = said["usage"], said["gate"], said["host"]
    fleet = said["list"] if sessions is None else sessions
    return (
        {} if fleet is None or usage is None else await chip_usage(call, fleet, usage, gate),
        None if info is None else await chip_build(call, info),
    )


def form_hosts(info: Mapping[str, Any]) -> list[dict[str, Any]]:
    """New session's **Host** pick (§4.5a New session **the form**, TD-284 slice 3): this host, then each
    `nodes:` entry of `hosts.yml` at a home, a container marked so, one with no live link disabled
    with its reason (`host`'s `links`, §4.4a). A node lists itself alone: its home routes the rest."""
    here = host_name()
    out: list[dict[str, Any]] = [{"name": here, "up": True, "note": "", "why": ""}]
    if hosts.is_node():
        return out
    links = info.get("links") or {}
    boxes = container_nodes()
    for name in hosts.nodes():
        if name == here:
            continue
        link = links.get(name) or {}
        up = bool(link.get("up"))
        why = "" if up else f"unreachable: {link.get('why') or 'never linked'}"
        out.append({"name": name, "up": up, "note": "container" if name in boxes else "", "why": why})
    return out


def form_repos(repos: list[str]) -> list[dict[str, str]]:
    """New session's **Repo** pick (§4.5a New session **the form**, TD-284 slice 4): each registered
    checkout on this host as *name · path*, in the registry's order; one whose directory is gone
    is left out rather than offered to fail."""
    out = []
    for r in repos:
        p = Path(r).expanduser()
        if p.is_dir():
            out.append({"name": p.name, "path": str(p)})
    return out


def remote_repos(repos: list[str]) -> list[dict[str, str]]:
    """The Repo pick for another host (§4.4a *The New session form on another host*, TD-294): its
    registry's checkouts as `host_repos` gives them, as they are — whether each is there is that
    host's to say, and its create says it."""
    return [{"name": Path(r).name, "path": str(r)} for r in repos if str(r).strip()]


def silent(host: str, e: HTTPException) -> str:
    """What the form says where a read of `host` failed: the home's words when they name the host
    (*node1 did not answer: …*, *runs on node1: unreachable since …*), else *<host> did not answer*."""
    detail = str(e.detail)
    return detail if host in detail else f"{host} did not answer: {detail}"


class HostSilent(ValueError):
    """The picked host did not answer a read the form needs: said in the note's place (§4.5a)."""


def away_host(host: str) -> str:
    """The picked host when it is not this one, else "" — the form reads this host as it always has."""
    h = host.strip()
    return h if h and h != host_name() else ""


def unanswered(host: str, e: HTTPException | str) -> str:
    """Add entry's words for a read of the team's host that failed (§4.5a *Open a session*, TD-1064):
    *<host> did not answer*, whichever read met it, with what the home said after it."""
    detail = str(e.detail if isinstance(e, HTTPException) else e)
    return detail if detail.startswith(f"{host} did not answer") else f"{host} did not answer: {detail}"


def entry_held_why(got: Mapping[str, Any], name: str) -> str:
    """Add entry's words for a name check's verdict (§4.5a *Add entry form: Name*), or "" where it is
    free: an exited or closed holder is not free here, where New session would supersede it."""
    verdict = got.get("verdict")
    if verdict in ("live", "suspended"):
        return str(got.get("message") or f"{name} is running — switch to it, or pick another name")
    if verdict == "supersede":
        return f"{name} names an exited session — pick another name"
    return ""


async def config_on(call: Any, host: str, directory: str) -> repoconfig.RepoConfig:
    """`directory`'s repo config on another host (§4.4a *The New session form on another host*,
    TD-294): `host_dir` gives the checkout's top level (`root`), and `repoconfig.load` reads its
    `.shiftlead.yml` and the role directories its `roles:` names through `host_files` — a team start's
    loader and reader, so the two cannot disagree (TD-313). The config's `read` blocks on the page's
    loop, so whatever resolves a role from it runs in a worker thread. Outside a checkout, the
    defaults for the directory, reading nothing there. A host that does not answer is `HostSilent`;
    a malformed file is `ValueError` in the loader's words."""
    try:
        seen = await call("host_dir", host=host, dir=directory)
    except HTTPException as e:
        raise HostSilent(silent(host, e)) from None
    root = str((seen or {}).get("root") or "")
    if not root:
        cfg = repoconfig.RepoConfig(root=Path(directory))
        cfg.read = repoconfig.unread  # never this host's disk at the same path
        return cfg
    read = teams.reader_on(files_on(call, asyncio.get_running_loop()), host, Path(root))
    try:
        cfg = await asyncio.to_thread(repoconfig.load, root, read=read)
        cfg.venv = teams.node_venv(host, host_name())  # a container node's briefs name its own launcher (TD-1014)
        return cfg
    except OSError as e:  # the host stopped answering between the two reads
        raise HostSilent(str(e)) from None


def files_on(call: Any, loop: asyncio.AbstractEventLoop) -> teams.Files:
    """`teams.Files` over the page's async `call`, for a compose run in a worker thread: Start on
    another host reads the role's brief there with `host_files` (§4.4a *The New session form on
    another host*, TD-294), through `teams.reader_on` — the team start's reader, confined to the
    checkout. A host that does not answer is `OSError`, which the role reports as its brief unread."""

    def files(host: str, directory: str, paths: list[str]) -> dict[str, str | None]:
        try:
            got = asyncio.run_coroutine_threadsafe(call("host_files", host=host, dir=directory, paths=paths), loop)
            return dict((got.result() or {}).get("files") or {})
        except HTTPException as e:
            raise OSError(silent(host, e)) from None

    return files


def repo_of(choices: list[dict[str, str]], directory: str) -> str:
    """The Repo choice a prefilled directory is (its path), or "" for *another directory…*."""
    if not directory.strip():
        return choices[0]["path"] if choices else ""
    want = os.path.realpath(os.path.expanduser(directory.strip()))
    return next((c["path"] for c in choices if os.path.realpath(c["path"]) == want), "")


async def attach_piece(
    call: Callable[..., Any],
    who: dict[str, Any],
    file: UploadFile | None,
    upload: str,
    offset: int,
    total: int | None,
    cancel: str,
) -> dict[str, Any]:
    """One piece of one file up the attach road (design §4.4 *Attachment drop*, TD-478), for `who` —
    `{id}`, a session's, or `{draft}`, the Add entry form's (§4.4 *The Add entry form's draft*,
    TD-630) — handed to the host agent's `attach`. A piece past `paths.ATTACH_PIECE_BYTES` is refused
    here (413) before the host agent is asked; `cancel` names its `upload`. Answers the route's JSON:
    `{path}` for the last piece, `{upload, bytes}` for one before it, `{cancelled}`; a draft's answer
    carries `draft`, the token the form names on every later piece."""
    if cancel:
        if not upload:
            raise HTTPException(400, "attach: cancel names the upload it cancels")
        got = await call("attach", **who, upload=upload, cancel=True)
        return {"ok": True, "cancelled": True, **_drafted(got)}
    if file is None:
        raise HTTPException(400, "attach: send the file's piece as `file`")
    raw = await file.read(paths.ATTACH_PIECE_BYTES + 1)
    if len(raw) > paths.ATTACH_PIECE_BYTES:
        mib = paths.ATTACH_PIECE_BYTES // (1024 * 1024)
        raise HTTPException(413, f"a piece of {file.filename or 'the file'} is past the {mib} MiB a piece may be")
    params: dict[str, Any] = {**who, "name": file.filename or "", "data": base64.b64encode(raw).decode("ascii")}
    if upload:
        params.update(upload=upload, offset=offset)
    elif total is not None:
        params["total"] = total
    got = await call("attach", **params)
    if "path" in got:
        return {"ok": True, "path": got["path"], **_drafted(got)}
    return {"ok": True, "upload": got["upload"], "bytes": got["bytes"], **_drafted(got)}


def _draft_of(body: dict[str, Any]) -> dict[str, str]:
    """The Add entry form's `draft`, where it attached files (TD-630): handed to the way out, which
    claims the folder at the press (§4.4 *The Add entry form's draft*); none where it attached nothing."""
    draft = body.get("draft")
    if draft is None or draft == "":
        return {}
    if not isinstance(draft, str):
        raise HTTPException(400, "draft is the token the form's first file was answered with")
    return {"draft": draft}


def _drafted(got: Any) -> dict[str, str]:
    """`draft` from an `attach` answer, where it carries one (TD-630)."""
    return {"draft": got["draft"]} if isinstance(got, dict) and got.get("draft") else {}


async def press_witnessed(call: Callable[..., Any], word: str, target: str, dir: str = "") -> None:
    """A person's press, witnessed at the home (§4.4 *The home keeps a log of what it witnesses*, `witness_press`,
    TD-1386) after its act succeeded — the New session form's Start, and the person route's **Not clear** (TD-1853,
    no `dir`); a refusal is swallowed, since the act stands whether or not it is recorded."""
    try:
        await call("witness_press", word=word, target=target, dir=dir)
    except Exception:  # noqa: BLE001 — the press is recorded or not; the act stands
        log.info("%s %s: the press was not witnessed", word, target)


# **Not clear** on a ledger entry (§4.10 rule 6, *a ledger entry*; TD-1853): the fixed words `ledger_decide` writes,
# `inbox.py`'s, which the row draws too
LEDGER_NOT_CLEAR = inbox_mod.LEDGER_NOT_CLEAR


def _repo_of_board(board: str) -> str:
    """The registry name of the checkout whose board `board` is, or `-` where no registered checkout holds it."""
    want = Path(board).expanduser().resolve()
    roots = [Path(r) for r in hosts.local_host().repos()]
    return next((r.name for r in roots if (r / workorders.board_rel(r)).resolve() == want), "-")


def _new_routes(app: FastAPI, h: SimpleNamespace) -> None:  # noqa: C901 — whole: it only registers this page's routes, and each of them is counted by itself
    """New session: the form, its checks, and a shell (design §4.5a *New session*)."""
    call = h.call

    @app.get("/new", response_class=HTMLResponse)
    async def new_form(
        request: Request,
        dir: str = "",
        adapter: str = "claude-code",
        resume: str = "",
        # design §4.5a **Resume with changes…** (TD-081 step 2): the same fields a one-press
        # Resume carries, filled into the form instead of used. `why` is set when a press that
        # should have been silent landed here, and the form says so rather than leaving a person
        # to wonder which of the two controls they pressed.
        name: str = "",
        profile: str = "",
        role: str = "",
        team: str = "",
        lane: str = "",
        controllers: str = "",
        unattended: str = "",
        where: str = "here",  # a worktree record's Resume with changes… (TD-145)
        worktree: str = "",
        prefilled: str = "",
        why: str = "",
        host: str = "",
        # the opening prompt **Start session** would have sent (§4.5a *Inbox row: ledger entry*, TD-678)
        prompt: str = "",
        press: str = "",  # `start`: the landing is **Start session**'s, and the warning says so
        nobody: str = "",  # **Tell me more**'s landing: no controller ticked, by the role or the team (§4.9i)
        login: str = "",  # after the cut-over, the Login pick's choice (§4.9e, TD-2068)
        # **Start session** on a part of *Entries to review* with no place (§4.9f *The calls*): the part the form's
        # create names, and the draft folder that holds the copies of its files
        intake_part: str = "",
        draft: str = "",
        # opened by **+ Session ▾** → *Agent* or `n` (§4.9f): its **Start session** opens the Focus in its own window
        pop: str = "",
    ):
        profs, default = profiles_mod.load()
        # after the cut-over the Profile pick is a **Login** pick over the home's own host's logins (§4.9e *A session
        # the person starts*, TD-2068); a host agent that does not serve the read leaves it to a typed login
        on_login = await asyncio.to_thread(teamstore.first_shape_off)
        logins_why, login_opts, last = "", [], {}
        if on_login:
            try:
                read = await call("tools")
            except HTTPException as e:
                read, logins_why = None, f"the host agent did not serve its logins: {e.detail}"
            try:  # an agent that keeps no last login: none stored, the read's order
                last = await call("last_login") if read is not None else {}
            except HTTPException:
                last = {}
            login_opts = [{**o, "host": host_name()} for o in login_options(read, last)]
            for node, got in await node_tools(call):  # a node's, from its last report (§4.2b, TD-2769)
                if not isinstance(got, HTTPException):
                    login_opts += [{**o, "host": node} for o in login_options(got, {})]
        picked_host = away_host(host) or host_name()
        host_opts = [o for o in login_opts if o["host"] == picked_host]
        form_teams = teams_for_form(sessions_now := await call("list"))
        # a form filled in from a record, or asked for a login, keeps that one; any other opens on the picked team's
        # login, and **Start session**'s landing is a start, not a record's (§4.9e, TD-3418)
        resumed = prefilled == "1" and press != "start"
        login_kept = resumed or bool(login or profile) or adapter == "shell"
        team_order = next((t["logins"] for t in form_teams if t["name"] == team), [])
        team_login = None if login_kept else teamstore.own_login(team_order, [o["key"] for o in host_opts])
        # with no team's login, a form filled in stays with its tool: **Start session**'s landing on the last used of
        # the tool its press starts (`login_open`, which the page's script falls back to as well)
        tool = adapter if prefilled == "1" else ""
        tool_last = last if picked_host == host_name() else {}
        lands = prefilled == "1" and press == "start" and not login_kept
        login_open = login_prefill(host_opts, "", "", tool, tool_last) if on_login and lands else ""
        # registered repos (design §5 *Repos*: the home's roster and agent-cadence's, or `repos_registry`) first,
        # then recent directories; phase 1 reads the local host's file directly
        repos = hosts.local_host().repos()
        recent = repos + [d for d in await call("recent_dirs") if d not in repos]
        # a form filled in for another host (Resume with changes…) reads that host's registry (TD-294)
        picks, repo_why = form_repos(repos), ""
        if elsewhere_host := away_host(host):
            got = await repos_on(elsewhere_host)
            picks, repo_why, recent = got["repos"], got["why"], [r["path"] for r in got["repos"]]
        # design §4.5a New session **Controllers** picker (§4.8): the candidates are the sessions
        # holding `control` — nothing else could act on the new session anyway — live, or a seat on
        # call, whose id and grant survive the close for whoever fills it (TD-269, built by TD-276)
        control_holders = [
            {"id": o["id"], "name": o.get("name") or o["id"], "on_call": teamrun.on_call(o)}
            for o in sessions_now
            if has_control(o.get("capabilities")) and (not is_ended(o) or teamrun.on_call(o))
        ]
        # design §4.5a New session **Role** pick: the built-ins, plus what the prefilled directory's
        # repo redefines; `/api/roles` refreshes the list as the directory is typed (TD-040 step a).
        roles = await roles_view(dir, host)
        # §4.5a New session **Saved ▾** (TD-3248): the folder's count, drawn where above none; its menu reads again
        saved_count = len((await asyncio.to_thread(saved_prompts.read))["rows"])
        return templates.TemplateResponse(
            request,
            "new.html",
            {
                "saved_count": saved_count,
                "intake_part": intake_part,
                "intake_draft": draft,
                "pop": pop,
                "host": host_name(),
                "active": "Sessions",
                "usage": await chip_usage(call, sessions_now),
                "build_chip": await chip_build(call),
                "profiles": profs,
                "default_profile": default,
                "recent": recent,
                "form_repos": picks,
                "repo_pick": repo_of(picks, dir),
                "repo_host": elsewhere_host or host_name(),
                "repo_why": repo_why,
                "form_hosts": form_hosts(await call("host")),
                # the Profile pick's last choice (§4.5a New session **the form**, TD-284 slice 2)
                "shell_pick": SHELL_PICK,
                # each of Host, Project and Profile ends its note with its file and **Open file**
                "files": {
                    "hosts": str(hosts.hosts_file()),
                    "profiles": str(profiles_mod.profiles_file()),
                    "logins": str(logins.path()),  # the pick's file after the cut-over (TD-2068)
                    "org": str(orgmod.org_file()),
                },
                "control_holders": control_holders,
                "on_login": on_login,
                "login_opts": login_opts,
                "login_host": picked_host,
                "login_here": bool(host_opts),  # the picked host has logins to pick, so none is typed
                "logins_why": logins_why,
                # design §4.5a New session **Grants** checkboxes: the grants a record may hold
                # (`sessionorc.models.GRANTS`, the same list `ao new --grant` offers), each with
                # the one-line warning the row asks for.
                "grants_all": list(GRANTS),
                # Jinja renders a missing key as empty, so a grant added to GRANTS without a note
                # would ship a silent, unexplained checkbox. Say so on the page instead (review of
                # PR #141); the test still fails first for anyone who runs them.
                "grant_notes": {g: GRANT_NOTES.get(g) or UNDESCRIBED_GRANT for g in GRANTS},
                "roles": roles["roles"],
                "default_controllers": roles.get("controllers") or [],
                # design §4.5a New session **Team** picker (§4.9 *A person in the team*, TD-173)
                "form_teams": form_teams,
                "login_kept": login_kept,
                "login_open": login_open,
                "prefill": {
                    "dir": dir,
                    "adapter": adapter,
                    "resume": resume,
                    "name": name,
                    "profile": profile or tool_profile(profs, default, adapter),
                    "role": role,
                    "team": team,
                    "lane": lane,
                    "controllers": [c for c in controllers.split(",") if c.strip()],
                    "unattended": unattended == "on",
                    "where": "worktree" if where == "worktree" else "here",
                    "worktree": worktree,
                    "host": host,
                    "prefilled": prefilled == "1",
                    "why": why,
                    "prompt": prompt,
                    "press": press,
                    "nobody": nobody == "1",
                    "login": login_prefill(host_opts, login or team_login or "", profile, tool, tool_last)
                    if on_login
                    else "",
                    # another host's record: its login typed, as its profile names it (§4.9e *A record's `profile`*)
                    "login_typed": (login or (profile if ":" in profile else f"{adapter}:{profile}"))
                    if on_login and not host_opts and away_host(host) and (login or profile) and adapter != "shell"
                    else "",
                },
            },
        )

    def _roles_for(dir: str) -> dict[str, Any]:
        """The presets that resolve in `dir`'s repo, and the repo's `controllers:` default, for the
        form's pick-list and the Controllers picker's prefill (design §4.5a, §4.8 "Defaults fill
        membership at launch"). A malformed `.shiftlead.yml` is reported, not raised: the form still
        renders with the built-ins, and Start says what is wrong."""
        try:
            cfg = repoconfig.discover(dir or os.getcwd())
            found = [r.to_dict() for r in repoconfig.roles(cfg)]
        except ValueError as e:
            return {"roles": [r.to_dict() for r in repoconfig.roles(repoconfig.RepoConfig())], "error": str(e)}
        return {"roles": found, "controllers": cfg.controllers, "file": str(cfg.path) if cfg.path else None}

    async def roles_view(dir: str, host: str = "") -> dict[str, Any]:
        """`_roles_for` on the picked host (§4.4a *The New session form on another host*, TD-294):
        another host's repo config read there, the built-ins with the reason when it cannot be."""
        if not (h := away_host(host)):
            return _roles_for(dir)
        builtins = [r.to_dict() for r in repoconfig.roles(repoconfig.RepoConfig())]
        if not dir.strip():
            return {"roles": builtins}
        try:
            cfg = await config_on(call, h, dir.strip())
            found = [r.to_dict() for r in await asyncio.to_thread(repoconfig.roles, cfg)]
        except ValueError as e:  # HostSilent among them: said where the note is
            return {"roles": builtins, "error": str(e)}
        return {"roles": found, "controllers": cfg.controllers, "file": f"{h}:{cfg.path}" if cfg.path else None}

    async def repos_on(host: str) -> dict[str, Any]:
        """The Repo pick's choices on `host` (TD-294): this host's registry checked on this disk, another
        host's from `host_repos`; a host that does not answer gives none and says so."""
        if not (h := away_host(host)):
            return {"host": host_name(), "repos": form_repos(hosts.local_host().repos()), "why": ""}
        try:
            got = await call("host_repos", host=h)
        except HTTPException as e:
            return {"host": h, "repos": [], "why": silent(h, e)}
        return {"host": h, "repos": remote_repos([str(r) for r in (got or {}).get("repos") or []]), "why": ""}

    @app.get("/api/repos")
    async def api_repos(host: str = ""):
        """**Repo**'s choices on the picked host, re-read when Host changes (§4.5a, TD-294)."""
        return await repos_on(host)

    @app.get("/api/team_review")
    async def api_team_review(team: str = "", dir: str = "", host: str = ""):
        """The line under New session's **Team** picker (design §4.5a): the reader a session started
        in `team` from `dir` gets when its role has none — `dir`'s repo read on the picked host."""
        if not team:
            return {"review": None, "line": ""}
        if (h := away_host(host)) and dir.strip():
            try:
                cfg = await config_on(call, h, dir.strip())
            except ValueError as e:
                return {"review": None, "line": f"⚠ {e}"}
            return await asyncio.to_thread(team_reader, team, dir, cfg)
        return await asyncio.to_thread(team_reader, team, dir)

    @app.get("/api/team_line")
    async def api_team_line(team: str = "", line: str = ""):
        """New session's **member line** fill (design §4.5a, §4.9 *A member started from the form*, TD-1167):
        the line's next member as `ao team add` would create it — its name, profile, lane and brief, under a
        flow the current flow's — or `why` it cannot be started (a line the definition does not name, one
        that sits out, a team that is not running, a definition that does not resolve)."""
        org, _notes = org_here()
        sessions = await call("list")
        try:
            t_ = teams.find(org, team)
            got = await asyncio.to_thread(
                teamrun.next_members, org, team, host_name(), sessions, teamrun.files_via(rpc)
            )
        except (teams.TeamError, ValueError, OSError) as e:
            return {"team": team, "line": line, "why": str(e)}
        x = got.get(line)
        if x is None:
            return {"team": team, "line": line, "why": f"team {team} has no member line {line!r}"}
        if isinstance(x, str):
            return {"team": team, "line": line, "why": x}
        return {
            "team": team,
            "line": line,
            "name": x.name,
            "dir": str(x.dir),
            "profile": x.profile,
            "lane": list(x.lane),
            "prompt": x.prompt or "",
            "grants": list(x.grants),
            "not_running": teamrun.not_running(t_, sessions),
            "why": "",
        }

    @app.get("/api/roles")
    async def api_roles(dir: str = "", host: str = ""):
        return await roles_view(dir, host)

    def _saved_prompts() -> dict[str, Any]:
        got = saved_prompts.read()
        for r in got["rows"]:
            r["file_link"] = editor_file_link(str(Path(got["folder"]) / r["file"]))
        got["folder_link"] = editor_link(got["folder"])
        # whether the person's editor has a file form (§4.5 *The page edits no prompt*): the Saved tab draws ✎, + New
        # and Open folder only where it has; else its foot reads the folder's path (TD-3249)
        got["file_form"] = editor_file_link(str(Path(got["folder"]) / "untitled.md")) is not None
        return got

    @app.get("/api/saved_prompts")
    async def api_saved_prompts():
        """The person's saved prompts (design §4.5 *Saved prompts*, TD-3248): `{folder, rows, more, error,
        folder_link, file_form}`, each row with its `file_link` for ✎ — null where the editor has no file form. Read
        at each ask, never per delta; a missing folder is made with the first two."""
        return await asyncio.to_thread(_saved_prompts)

    @app.post("/api/saved_prompts/new")
    async def api_saved_prompts_new():
        """**+ New** (§4.5 *The page edits no prompt*, TD-3248): the UI writes `untitled.md` (`untitled-2.md`, …)
        itself — the page is the person's, so no host-agent RPC — and answers `{file, file_link}`, or `{error}` in
        the system's words, which the page toasts. It seeds nothing."""
        try:
            made = await asyncio.to_thread(saved_prompts.new_file)
        except OSError as e:
            return {"error": e.strerror or str(e)}
        return {"file": made.name, "file_link": editor_file_link(str(made))}

    @app.post("/new")
    async def new_submit(  # noqa: C901 — TD-3732
        request: Request,
        name: str = Form(...),
        dir: str = Form(...),
        # the form sends none: Profile is the one tool pick (§4.5a New session **the form**, TD-284), and
        # the adapter is the picked profile's; `ao`-shaped posts and the tests may still name one
        adapter: str = Form(""),
        profile: str = Form(""),
        prompt: str = Form(""),
        resume: str = Form(""),
        unattended: str = Form(""),
        where: str = Form("here"),
        worktree: str = Form(""),
        role: str = Form(""),
        lane: str = Form(""),
        team: str = Form(""),
        until: str = Form(""),
        at: str = Form(""),
        controller: Annotated[list[str], Form()] = NO_CONTROLLERS,
        grant: Annotated[list[str], Form()] = NO_GRANTS,
        host: str = Form(""),
        line: str = Form(""),
        keep: str = Form(""),
        # after the cut-over the Login pick, a login typed for a node, and the optional Model (§4.9e, TD-2068)
        login: str = Form(""),
        login_typed: str = Form(""),
        model: str = Form(""),
        # **Start session** on a part of *Entries to review* (§4.9f): sent only from the form it opened
        intake_part: str = Form(""),
        draft: str = Form(""),
    ):
        if team.strip() and line.strip() and unattended == "on" and not resume.strip():  # a Resume is the record's
            # a Role a member line names under a Team pick starts **a member** (§4.5a New session
            # **member line** fill, §4.9 *A member started from the form*, TD-1167): `ao team add`'s road
            if intake_part:
                raise HTTPException(400, "a team member is not started on an entry: leave the member line empty")
            done = await member_submit(team.strip(), line.strip(), keep == "on", name, prompt, lane, profile)
            if not wants_json(request):
                return done
            where_to = done.headers.get("location", "")
            return JSONResponse({"id": where_to.removeprefix("/focus/") if where_to.startswith("/focus/") else ""})
        # the Host pick (TD-284 slice 3): sent only when it names another host — the home routes the
        # create there (§4.4a) — so a form on one host posts exactly what it always did (§4.4 skew rule)
        elsewhere = {"host": host.strip()} if host.strip() and host.strip() != host_name() else {}
        wt = None
        if where == "worktree":
            wt = worktree.strip() or naming.slug(name.strip() or "session")
        # The role preset (design §4.5a, §4.8) fills what the form left empty: the brief from its
        # template, the lane, its grants, and its profile unless one was picked. The Controllers
        # picker was prefilled from the repo's or preset's `controllers:` when the page loaded, so
        # what is ticked is what was meant — a person unticking the default is a decision.
        refs = [r.strip() for r in lane.split(",") if r.strip()]
        if profile == SHELL_PICK or login == SHELL_PICK:  # *shell (no agent)*, the pick's last choice
            adapter, profile, login = "shell", "", ""
        # after the cut-over the session starts on a login (§4.9e *A session the person starts*, TD-2068): the Login
        # pick's, or the one typed for a node; the role's profile is dropped and the login's tool is the adapter
        on_login = await asyncio.to_thread(teamstore.first_shape_off)
        if on_login and adapter != "shell" and profile.strip():
            raise HTTPException(400, "profiles went at the switch-over: name a login (design §4.9e)")
        launch = form_login(login.strip() or login_typed, model, adapter, on_login)
        adapter = launch.pop("adapter", adapter)
        preset = brief = ledger = made_from = cfg = None
        away = away_host(host)
        if adapter != "shell":
            try:
                # on another host, what the role resolves — its brief, the ledger, the team's reader —
                # is that host's repo, read there (§4.4a *The New session form on another host*, TD-294)
                cfg = (
                    await config_on(call, away, dir.strip())
                    if away
                    else repoconfig.discover(dir.strip() or os.getcwd())
                )
                ledger = cfg.ledger
                if role.strip():
                    # another host's config reads across the link, which blocks: off the loop
                    preset = (
                        await asyncio.to_thread(repoconfig.resolve_role, cfg, role.strip())
                        if away
                        else repoconfig.resolve_role(cfg, role.strip())
                    )
                    # a Team pick names the team's seat and manager in the brief, as a team start
                    # does for its members (`teams.brief_ids`, TD-253); `none` each without one
                    read = cfg.read if away else None
                    ids = (
                        await asyncio.to_thread(team_brief_ids, team.strip(), preset.name, cfg, read)
                        if team.strip()
                        else {}
                    )
                    # the person's own additions (§4.8, TD-1016), read at the home whatever host the session
                    # lands on: under the repo's root here, else the agent-cadence source among the home's. A typed
                    # prompt is the whole opening prompt, so no brief is composed and no layer read, as `ao new
                    # --prompt` reads none: a failed listing refuses only a start that would send the brief (§4.8
                    # *A listing that fails*, TD-1995)
                    if not prompt.strip():
                        person = await asyncio.to_thread(form_person, preset, None if away else str(cfg.root))
                        # off the loop: a brief's guide asks for the repo's pinned tree (§5, TD-3588)
                        brief, made_from = await asyncio.to_thread(
                            preset.compose, refs or None, read=read, person=person, **ids
                        )
            except (KeyError, ValueError) as e:
                raise HTTPException(400, str(e).strip('"')) from None
        # design §4.5a New session **Team** picker (§4.9 *A person in the team*, TD-173): a role's own
        # `review:` wins, else the team's reader, as `ao new --team` fills it. The Controllers
        # picker was ticked with the team's live manager when the team was picked.
        profile = "" if launch else profile or (preset.profile if preset else None) or ""
        adapter = adapter or profile_adapter(profile)
        review = await asyncio.to_thread(role_review, preset)
        if team.strip() and adapter != "shell":
            got = await asyncio.to_thread(
                team_reader, team.strip(), dir.strip(), cfg if away else None, preset.name if preset else None
            )
            if got.get("flow") or review is None:  # under a flow the flow's reader, its own set aside (§4.9c)
                review = got["review"]
        text = prompt.strip() or brief
        # what the brief was made from (design §6 rule 7, TD-217): only when the brief is the preset's
        made_from = None if prompt.strip() else made_from
        # §4.9 *Home and reach*: the badge and the Project block are the directory's repo's, as
        # `ao new`'s are, from the same function — there is no Project picker (TD-722). A one-repo
        # project adds no block, and a directory in no known checkout carries neither.
        project, block = await asyncio.to_thread(
            lambda: teams.reach_block(org_here()[0], dir.strip() or os.getcwd(), away or host_name())
        )
        if block and adapter != "shell":
            text = block + text if text else block
            made_from = repoconfig.prefixed(made_from, block)
        s = await call(
            "create",
            name=name.strip() or "session",
            dir=dir.strip(),
            adapter=adapter,
            profile=profile,
            prompt=text,
            resume=resume.strip() or None,
            unattended=unattended == "on",
            **teams.gate_prompts(unattended == "on"),  # the usage gate's two texts (§6, TD-100)
            worktree=wt,
            repo=dir.strip() if wt else None,
            # The Grants checkboxes were ticked from the preset when the page loaded and as the
            # Role changed (design §4.5a), so what is ticked is what was meant — including an
            # untick, which is a person deciding this session does not get the grant.
            capabilities=[g for g in dict.fromkeys(grant) if g in GRANTS],
            # a `with-td-` name's empty lane stays empty (§4.5 screen 12 *Beside another holder*, TD-1984)
            lane=refs or (list(preset.lane) if preset and not is_beside(name.strip()) else []),
            role=preset.name if preset else "",
            review=review,  # who reads its PRs (design §4.9b *The reader*): the role's, else the team's
            # §4.8 *A role has a context bound*: a default one only for an unattended session (TD-249)
            context_bound=preset.bound_for(unattended == "on") if preset else None,
            **({"prompt_from": made_from} if made_from else {}),
            ledger=ledger,
            controllers=[c for c in controller if c.strip()],
            project=project,  # a badge (§9 invariant 9): the directory's repo's project, as `ao new` sets it
            team=team.strip(),  # the badge and the group, as `ao new --team` sets it (§4.9)
            **stop_fields(until, unattended == "on"),
            **start_fields(at, unattended == "on"),
            # the part is `session` once this lands, and its files' draft is this session's
            **({"intake_part": intake_part, **({"draft": draft} if draft else {})} if intake_part else {}),
            **elsewhere,
            **launch,
        )
        if s.get("state") != "scheduled":  # a scheduled start starts nothing yet, so it is no press (§4.4)
            await witness_press("new-session", team.strip(), dir.strip())  # no team: the home names the repo
        # a scheduled record has no terminal yet: the Org shows its card with the *starts* note (§4.5a At)
        if wants_json(request):  # the form **+ Session ▾** opened: the page puts the Focus in its own window
            return JSONResponse({"id": "" if s.get("state") == "scheduled" else s["id"]})
        return RedirectResponse("/" if s.get("state") == "scheduled" else f"/focus/{s['id']}", status_code=303)

    async def witness_press(word: str, target: str, dir: str) -> None:
        await press_witnessed(call, word, target, dir)

    async def member_submit(  # noqa: C901 — TD-3732
        team: str, line: str, keep: bool, name: str, prompt: str, lane: str, profile: str
    ) -> RedirectResponse:
        """The form's member start (TD-1167): `teamrun.add` — run-only, what the person typed over the line's
        the record's for its run; or ticked *keep as a team member*, the line's size one higher and the
        member the line's alone. Refused on a team that is not running, as `ao team add` is."""
        if hosts.is_node():
            raise HTTPException(409, node_org_note())
        org, _notes = org_here()
        fields: dict[str, Any] = {}
        if not keep:
            try:
                x = (
                    await asyncio.to_thread(
                        teamrun.next_members, org, team, host_name(), await call("list"), teamrun.files_via(rpc)
                    )
                ).get(line)
            except (teams.TeamError, ValueError, OSError) as e:
                raise _team_http(e) from None
            if isinstance(x, teams.Launch):
                refs = [r.strip() for r in lane.split(",") if r.strip()]
                if name.strip() and name.strip() != x.name:
                    fields["name"] = name.strip()
                if prompt.strip() and prompt.strip() != (x.prompt or "").strip():
                    fields.update(prompt=prompt.strip(), prompt_from=None)
                if refs and refs != list(x.lane):
                    fields["lane"] = refs
                if profile and profile != SHELL_PICK and profile != x.profile:
                    fields.update(profile=profile, adapter=profile_adapter(profile))
        try:
            got = await asyncio.to_thread(teamrun.add, rpc, org, team, line, host_name(), keep=keep, fields=fields)
        except (teams.TeamError, ValueError, AgentError, AgentUnavailable) as e:
            raise _team_http(e) from None
        made = got.get("created")
        made = [made] if isinstance(made, dict) else list(made or []) + list(got.get("adopted") or [])
        sid = next((r.get("id") for r in made if isinstance(r, dict) and r.get("id")), None)
        where = next((str(r.get("dir")) for r in made if isinstance(r, dict) and r.get("dir")), "")
        if sid:
            await witness_press("new-session", team, where)
        return RedirectResponse(f"/focus/{sid}" if sid else "/", status_code=303)

    @app.post("/shell")
    async def shell(request: Request, dir: str = Form(...), name: str = Form("")):  # unnamed: the agent names it
        s = await call("create", name=name, dir=dir, adapter="shell")
        if wants_json(request):  # **+ Session ▾** → *Shell*: the page puts its Focus in a window of its own
            return JSONResponse({"id": s["id"]})
        return RedirectResponse(f"/focus/{s['id']}", status_code=303)

    def wants_json(request: Request) -> bool:
        """A press that opens its own window asks for the id in place of the redirect (§4.9f, TD-3637)."""
        return request.headers.get("accept", "").startswith("application/json")

    @app.get("/api/dir_check")
    async def api_dir_check(dir: str = "", host: str = ""):
        """*another directory…*'s check as it is typed (§4.5a New session **the form**, TD-284 slice 4):
        whether the directory is there on the picked host (`host_dir` for another, TD-294), in the
        words the form prints. A host that does not answer is `exists: null`: said, never a refusal."""
        d = dir.strip()
        if (h := away_host(host)) and d:
            try:
                ok = bool((await call("host_dir", host=h, dir=d) or {}).get("exists"))
            except HTTPException as e:
                return {"dir": d, "exists": None, "why": silent(h, e)}
            return {"dir": d, "exists": ok, "why": "" if ok else f"no such directory on {h}"}
        ok = bool(d) and await asyncio.to_thread(lambda: Path(d).expanduser().is_dir())
        # whether **Where** may offer a worktree (TD-296 #3): a directory in no checkout has none to make
        git = bool(await asyncio.to_thread(gitinfo.toplevel, Path(d).expanduser())) if ok else None
        return {"dir": d, "exists": ok, "git": git, "why": "" if ok or not d else f"no such directory on {host_name()}"}

    @app.get("/api/worktrees")
    async def api_worktrees(repo: str = "", host: str = ""):
        """**Where**'s *or one nobody is in:* (§4.5a New session **the form**, TD-284 slice 4): the repo's
        worktrees under its main checkout's `.claude/worktrees/` that hold no live session and no agent
        the adapters can see — the occupancy check's reading of each — by name, for the chips."""
        if not repo.strip():
            return {"repo": "", "worktrees": []}
        if h := away_host(host):  # listed and their occupancy read where they are (§4.4a, TD-294)
            try:
                got = await call("host_worktrees", host=h, repo=repo.strip())
            except HTTPException as e:
                return {"repo": repo, "worktrees": [], "why": silent(h, e)}
            listed = (got or {}).get("worktrees") or []
            return {
                "repo": repo,
                "worktrees": [{"name": w["name"], "path": w["path"]} for w in listed if not w["occupied"]],
            }
        try:
            root = await asyncio.to_thread(gitinfo.worktree_path, Path(repo.strip()).expanduser(), "")
        except gitinfo.WorktreeError:
            return {"repo": repo, "worktrees": []}

        def listed() -> list[Path]:
            try:
                return sorted(p for p in root.iterdir() if (p / ".git").exists()) if root.is_dir() else []
            except OSError:
                return []

        found = await asyncio.to_thread(listed)
        # one worktree the agent cannot read is left out, not the list (review of #951)
        held = await asyncio.gather(*(call("occupancy", dir=str(p)) for p in found), return_exceptions=True)
        free = [
            {"name": p.name, "path": str(p)}
            for p, o in zip(found, held, strict=True)
            if isinstance(o, dict) and not o.get("occupants")
        ]
        return {"repo": repo, "worktrees": free}

    @app.get("/api/room")
    async def api_room(host: str = ""):
        """The New session form's **Room** note (§4.5a *New session — the form*, §4.9 *Room on a host*, TD-2887): the
        picked host's `host_room`, and where it has none, the words drawn under Start, which disable nothing. A host
        that does not answer draws no note: its other readings say so."""
        try:
            got = await call("host_room", host=away_host(host))
        except HTTPException:
            return {"room": None, "note": ""}
        words = roomwait.room_words(got) if isinstance(got, dict) and not got.get("room", True) else ""
        full = isinstance(got, dict) and got.get("why") == "full"
        tail = " — this session starts over it" if full else " — this session starts anyway"
        return {"room": got, "note": words + tail if words else ""}

    @app.get("/api/occupancy")
    async def api_occupancy(dir: str = "", host: str = ""):
        if not dir.strip():
            return {"dir": "", "occupants": [], "git": False}
        if h := away_host(host):  # the picked host's reading (§4.4a, TD-294): who holds the slot there
            try:
                got = await call("host_occupancy", host=h, dir=dir.strip())
            except HTTPException as e:
                return {"dir": dir.strip(), "occupants": [], "git": False, "why": silent(h, e)}
        else:
            got = await call("occupancy", dir=dir.strip())
        if isinstance(got, dict) and got.get("occupants"):
            # a holder that is a seat says so, with its state and claim (§4.5a, TD-387); the fleet the
            # page reads, so a list that fails leaves the plain *in use by* words
            with contextlib.suppress(HTTPException):
                got["seat"] = cards_mod.seat_occupant(list(got["occupants"]), await call("list"), datetime.now(UTC))
        return got

    @app.get("/api/name_check")
    async def api_name_check(dir: str = "", name: str = "", worktree: bool = False, host: str = ""):
        """What §4.1's name rule would do (design §4.5a, TD-030): the New session form asks as you
        type, the way it already asks about directory occupancy. `worktree` puts the name in the
        repo's scope, which is where the session would actually land."""
        if not (dir.strip() and name.strip()):
            return {"id": "", "name": name, "verdict": "free", "holder": None, "message": ""}
        on = {"host": host.strip()} if host.strip() and host.strip() != host_name() else {}  # the Host pick's
        return await call(
            "name_check", dir=dir.strip(), name=name.strip(), repo=dir.strip() if worktree else None, **on
        )

    # -- Add entry (design §4.9 *Add an entry to the ledger*, §4.5a **Add entry…**, TD-219 slice 3) ---

    async def entry_name_why(root: str, name: str) -> str:
        """§4.5a *Add entry form: Name* (TD-675, built by TD-677): why `name` cannot be **Open a
        session**'s, or `""` when it is free — the one test for the default and a typed name alike. The
        name is the session's, its worktree's and its branch's unchanged, so §4.1's slug must leave it
        as it is; then the name check in the repo's scope (an exited holder is not free here: an
        entry's session is new work), no worktree of that name, and no local branch of that name
        (`ensure_worktree` would start the session on it)."""
        if naming.slug(name) != name:
            return ENTRY_SLUG_WHY
        if why := entry_held_why(await call("name_check", dir=root, name=name, repo=root), name):
            return why
        with contextlib.suppress(gitinfo.WorktreeError):
            if (await asyncio.to_thread(gitinfo.worktree_path, Path(root), name)).exists():
                return f"a worktree named {name} exists — pick another name"
        if await asyncio.to_thread(entry_branch_exists, root, name):
            return f"a branch named {name} exists — the session would start on it; pick another name"
        return ""

    async def entry_name_on(host: str, path: str, container: bool, name: str, listed: set[str]) -> str:
        """`entry_name_why` on the team's host (§4.5a *Add entry form: Name*, TD-1064), in the row's
        order: the name check routed to `host`, the worktree from `listed` (the plan's one
        `host_worktrees`), the branch — the home's own read for a container node, whose checkout is
        the home's own directory, else `host_branch` — each against the node's checkout `path`. A read
        that fails, and a branch the host cannot tell, is `HostSilent` in the words the plan shows."""
        if naming.slug(name) != name:
            return ENTRY_SLUG_WHY
        try:
            got = await call("name_check", dir=path, name=name, repo=path, host=host)
        except HTTPException as e:
            raise HostSilent(unanswered(host, e)) from None
        if why := entry_held_why(got, name):
            return why
        if name in listed:
            return f"a worktree named {name} exists — pick another name"
        if container:
            exists: bool | None = await asyncio.to_thread(entry_branch_exists, path, name)
        else:
            try:
                exists = (await call("host_branch", host=host, dir=path, name=name) or {}).get("exists")
            except HTTPException as e:
                raise HostSilent(unanswered(host, e)) from None
            if exists is None:  # an older node without `branch`, or a read it could not make
                raise HostSilent(f"{host} did not say whether {name} is free")
        if exists:
            return f"a branch named {name} exists — the session would start on it; pick another name"
        return ""

    async def entry_place(  # noqa: C901 — TD-3732
        org: orgmod.Org, team: str, type_: str, repo: str, root: str, name: str
    ) -> tuple[dict[str, Any], repoconfig.RepoConfig | None]:
        """Where **Open a session** starts and with what name, on the team's host where `place:` puts
        the team on another (§4.9 *It runs on the team's host*, §4.5a *Open a session*, TD-1064):
        `{host, dir, why, role, ledger, default, name_why}`, and the repo config read on a machine node
        (None elsewhere: this host's and a container node's are the home's checkout, read as before).
        `why` is the host's refusal — the team's landing, no checkout there, the host silent — which
        disables the session way and never fails the plan, so the hand-off still reads it."""
        t = org.teams.get(team) if team else None
        here = host_name()
        away = (t.host or here) if t is not None else here
        if away == here:
            cfg = await asyncio.to_thread(repoconfig.discover, root)  # ValueError: the caller's 400
            role = await asyncio.to_thread(entry_role, org, team, type_)  # reads the team's flow from disk
            default = ""
            for n in range(1, ENTRY_TRIES + 1):
                cand = f"{ENTRY_PREFIX}-{n}"
                if not await entry_name_why(root, cand):
                    default = cand
                    break
            if not default:
                raise HTTPException(409, f"no {ENTRY_PREFIX}-<n> up to {ENTRY_TRIES} is free in {repo}")
            name_why = await entry_name_why(root, name) if name.strip() else ""
            out = {"host": "", "dir": root, "why": "", "role": role, "ledger": cfg.ledger}
            return {**out, "default": default, "name_why": name_why}, None
        assert t is not None  # `away` is another host only for a team's
        container = away in container_nodes()
        path = org.checkout(t.repo, away)
        node_dir = str(Path(path).expanduser()) if path is not None else ""
        why, node_cfg, files = "", None, None
        if team in org.unlanded:  # the start's own refusal; `teams.plan` is not run (§4.9 *Where a repo's team lands*)
            why = org.unlanded[team]
        elif path is None:
            why = teams.no_checkout(org, t.repo, away, "Open a session")
        elif not container:  # a machine node: its `.shiftlead.yml`, roles and ledger read there (§4.4a)
            try:
                node_cfg = await config_on(call, away, node_dir)
                files = files_on(call, asyncio.get_running_loop())
            except HostSilent as e:
                why = unanswered(away, str(e))
            except ValueError as e:
                why = str(e).strip('"')
        cfg = node_cfg
        if cfg is None and container and not why:
            cfg = await asyncio.to_thread(repoconfig.discover, root)
        role = await asyncio.to_thread(entry_role, org, team, type_, files)
        ledger = cfg.ledger if cfg is not None else repoconfig.DEFAULT_LEDGER
        listed: set[str] = set()
        if not why:
            try:
                got = await call("host_worktrees", host=away, repo=node_dir)  # once per plan, not per candidate
                listed = {str(w.get("name") or "") for w in (got or {}).get("worktrees") or [] if isinstance(w, dict)}
            except HTTPException as e:
                why = unanswered(away, e)
        out = {"host": away, "dir": node_dir, "role": role, "ledger": ledger}
        if why:
            return {**out, "why": why, "default": "", "name_why": why}, node_cfg
        default = ""
        try:  # a candidate that fails is skipped; the first read that fails ends the search
            for n in range(1, ENTRY_TRIES + 1):
                cand = f"{ENTRY_PREFIX}-{n}"
                if cand not in listed and not await entry_name_on(away, node_dir, container, cand, listed):
                    default = cand
                    break
        except HostSilent as e:
            return {**out, "why": str(e), "default": "", "name_why": str(e)}, node_cfg
        if not default:
            raise HTTPException(409, f"no {ENTRY_PREFIX}-<n> up to {ENTRY_TRIES} is free in {t.repo} on {away}")
        try:
            name_why = await entry_name_on(away, node_dir, container, name, listed) if name.strip() else ""
        except HostSilent as e:
            return {**out, "why": str(e), "default": default, "name_why": str(e)}, node_cfg
        return {**out, "why": "", "default": default, "name_why": name_why}, node_cfg

    async def entry_plan(repo: str, type_: str, name: str = "") -> dict[str, Any]:
        return (await entry_plan_cfg(repo, type_, name))[0]

    async def entry_plan_cfg(
        repo: str, type_: str, name: str = ""
    ) -> tuple[dict[str, Any], repoconfig.RepoConfig | None]:
        """What **Open a session** would start for `repo` (a registered checkout's name) and `type_`:
        the team whose `repo:` is the checkout, the role its `entries:` names (§4.9), the first
        `entry-<n>` free in the repo (`default`), the name the press takes — `name` as typed in the
        **Name** box, else the default — and `name_why`, why that name is not free (TD-677), the
        team's live manager, and the line under the button. `teams` are the servicing teams, those with a
        techlead seat first, in the order of the ledger's `Team` vocabulary as the home's repo reading carries it,
        else definition order (§4.10 *An entry handed to a seat*, TD-764)."""
        if type_ not in orgmod.ENTRY_TYPES:
            raise HTTPException(400, f"type is {' or '.join(orgmod.ENTRY_TYPES)}, not {type_!r}")
        root = next((p for p in hosts.local_host().repos() if Path(p).expanduser().name == repo), None)
        if root is None:
            raise HTTPException(404, f"no registered repo is named {repo!r} — ao repo --all lists them")
        root = str(Path(root).expanduser().resolve())
        org, _notes = await asyncio.to_thread(org_here)
        # no team definition is read after the cut-over (§4.9e)
        off = await asyncio.to_thread(teamstore.first_shape_off)
        team = "" if off else repo_teams(org, host_name()).get(root, "")
        try:
            place, node_cfg = await entry_place(org, team, type_, repo, root, name)
        except ValueError as e:
            raise HTTPException(400, str(e).strip('"')) from None
        role, default, name_why = place["role"], place["default"], place["name_why"]
        name = name if name.strip() else default
        manager, records = "", {}
        with contextlib.suppress(HTTPException):  # no list: the hand line reads as a seat nobody fills
            records = {r["id"]: r for r in await call("list")}
        if team:
            t, here = org.teams[team], host_name()
            mid = teams.manager_id(org, t, t.host or here, here)
            manager = mid if mid in {s["id"] for s in teamrun.live(list(records.values()))} else ""
        led = next(
            (
                v.get("ledger") or {}
                for v in (await h.repo_facts())[0].values()
                if isinstance(v, dict) and v.get("root") and str(Path(str(v["root"])).expanduser().resolve()) == root
            ),
            {},
        )
        said = led.get("declared_teams") or ()
        servicing = await asyncio.to_thread(teams.entry_servicing, org, root, host_name(), said, list(records.values()))
        return {
            "repo": repo,
            "root": root,
            "host": place["host"],  # the team's host where `place:` puts it on another, else "" (TD-1064)
            "dir": place["dir"],  # the repo's checkout there, which the create's `dir` and worktree base are
            "why": place["why"],  # why the session way is refused on that host; Add is not
            "ledger": place["ledger"],
            "type": type_,
            "team": team,
            "role": role,
            "name": name,
            "default": default,  # the **Name** box's prefill and placeholder (§4.5a, TD-677)
            "name_why": name_why,  # stands in place of the line, and disables **Open a session**
            "manager": manager,
            "line": entry_line(role, place["host"]),
            "teams": servicing,  # what `entry_add` is handed (TD-218)
        }, node_cfg

    h.entry_plan = entry_plan  # the Inbox's routes hand a live look's entry on by it (TD-3496)

    @app.get("/api/entry/plan")
    async def api_entry_plan(repo: str = "", type: str = "debt", name: str = ""):
        """The Add entry form's line under **Open a session** (§4.5a), read as the Type changes, the
        **Name** box's verdict as the person types (`name=`, TD-677), and the teams that service the repo
        (`teams`, for the **Team** pick, TD-740)."""
        return await entry_plan(repo, type, name)

    @app.post("/api/entry/attach")
    async def api_entry_attach(
        file: UploadFile | None = None,
        draft: str = Form(""),
        upload: str = Form(""),
        offset: int = Form(0),
        total: int | None = Form(None),
        cancel: str = Form(""),
    ):
        """§4.5a *Add entry form: Attach / drop / paste* (TD-630, built by TD-633): the composer's
        pieces with the form's `draft` in place of a session — `""` on the form's first file, which the
        host agent answers with a new `draft-<8 hex>`, and that token on every later piece and file
        (§4.4 *The Add entry form's draft*). Every answer carries `draft`; the path is final."""
        return JSONResponse(await attach_piece(call, {"draft": draft}, file, upload, offset, total, cancel))

    @app.get("/api/entry/form")
    async def api_entry_form(draft: str = "", press: str = ""):
        """§4.9f *The form* (TD-3637): what **Goes to** holds — every repo the home reads that has a ledger, in the
        registry's order, each with whether it has a techlead (the line where it has none) and the machine its team runs
        on where that is another — and whether **Personal** is one of them. With `draft`, the form's kept token, also
        `draft_gone` (the home no longer holds its files) and `draft_used` (they went with something already); with
        `press`, the id of an Add never seen to land, also `press`: what became of it."""
        asked = {k: v for k, v in (("draft", draft), ("press", press)) if v}
        reading = await call("intake", **asked)
        roots = {Path(p).name: p for p in hosts.local_host().repos()}

        def has_ledger(repo: str) -> bool:
            root = Path(roots.get(repo, repo)).expanduser()
            try:
                return (root / repoconfig.discover(str(root)).ledger).exists()
            except ValueError:  # a config that cannot be read is the Repo page's to say; the repo is still offered
                return True

        places = [p for p in reading.get("places") or () if await asyncio.to_thread(has_ledger, p["repo"])]
        said = {k: reading[k] for k in ("draft_gone", "draft_used", "press") if k in reading}
        return {"places": places, "personal": bool(reading.get("personal")), **said}

    @app.post("/api/entry/add")
    async def api_entry_add(request: Request):
        """§4.5a **+ Entry** → **Add** (§4.9f *The form*, TD-3637): `{words, place, priority, team, draft}` to
        `intake_add`, the person's own, an operation where the page names one, so one sent twice is one note. Answers
        what the home did (`intake_add`'s `{id, place, handed, why, …}`), from which the page words its toast."""
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        if not isinstance(body, dict):
            raise HTTPException(400, "send {words, place}")
        keys = ("words", "place", "priority", "team")
        got = await call(
            "intake_add",
            source="page",
            **{k: str(body.get(k) or "") for k in keys},
            **_draft_of(body),
            **_press_args(body),
        )
        if running := _still_running(got):
            return {"ok": True, **running}
        return {"ok": True, **(got if isinstance(got, dict) else {})}

    @app.post("/api/entry/session")
    async def api_entry_session(request: Request):  # noqa: C901 — TD-3732
        """§4.5a Add entry form → **Open a session** (TD-219 slice 3): `{repo, type, priority, words, name}` starts
        an **interactive** session in a new worktree of the repo, named what the **Name** box holds
        (`name`, else the plan's `entry-<n>`; a name not free is refused 409 in the box's words, TD-677),
        in its team as a person's own session is (§4.9 *A person in the team*) with the role `entries:`
        names for the Type — `plain` with no badge where no team services the repo — at the prompt: no
        opening prompt and no brief.
        `entry.md`'s lines, filled with `ADDED_ENTRY`'s constant phrases, are the session's **start context** (§4.3,
        TD-283 part 2): the same text for every Add entry start, so it is read from the prompt cache (§4.3 *The shared
        text goes in the system prompt, the per-start text after it*, TD-1664); it holds them from its start with no
        turn run for them, and Focus draws them in the Session card's **told at start** row.
        Answers `{id, text}`: the composer's text — the values block (`entry_values`), then a blank line and the
        person's words when there are any — which the page keeps in the browser as that session's draft and the
        person may edit before sending; nothing is typed into the pane, and the record holds the lines, never the
        values or the words."""
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        if not isinstance(body, dict):
            raise HTTPException(400, "send {repo, type, words}")
        repo, type_, name = (str(body.get(k) or "") for k in ("repo", "type", "name"))
        priority = str(body.get("priority") or "").strip().lower() or "medium"  # the **Priority** pick (TD-851)
        if priority not in orgmod.ENTRY_PRIORITIES:
            raise HTTPException(400, f"an entry's priority is {', '.join(orgmod.ENTRY_PRIORITIES)}, not {priority!r}")
        plan, node_cfg = await entry_plan_cfg(repo, type_ or "debt", name)
        if plan["name_why"]:  # taken between the check and the press: refused, never replaced by another
            raise HTTPException(409, plan["name_why"])  # the host's refusal too, never a create on the home's path
        root, team, away = plan["root"], plan["team"], plan["host"]
        try:
            cfg = node_cfg or await asyncio.to_thread(repoconfig.discover, root)
            roles = (await asyncio.to_thread(org_here))[0].roles
            # a machine node's config reads across the link, blocking on this loop: a worker thread's
            preset = await asyncio.to_thread(repoconfig.resolve_role, cfg, plan["role"], roles)
            review = await asyncio.to_thread(role_review, preset)
            if team:  # a role's own `review:` wins, else the team's reader (§4.9) — under a flow, the flow's (§4.9c)
                got = await asyncio.to_thread(team_reader, team, root, node_cfg, preset.name)
                if got.get("flow") or review is None:
                    review = got["review"]
        except (KeyError, ValueError) as e:
            raise HTTPException(400, str(e).strip('"')) from None
        except OSError as e:  # the node stopped answering between the plan and the role or its reader
            raise HTTPException(409, unanswered(away, str(e))) from None
        # the `project` badge, as New session's: the repo's project, from the same function (§4.9, TD-1043);
        # the badge alone, since this session starts at the prompt with no text to carry a Project block
        project, _block = await asyncio.to_thread(lambda: teams.reach_block(org_here()[0], root, host_name()))
        # the person's own `entry.md` additions follow the package's (§4.8 *The person's own additions*, TD-1016),
        # read at the home whatever host the session lands on; a listing that fails refuses the start by name
        # — and the record keeps the parts beside the joined text, so the *told at start* row heads each by its
        # source (§4.5a, TD-1017)
        try:  # the repo's own words on how a question is written (§4.4b), read as its config was, a node's too
            moved = await asyncio.to_thread(repoconfig.moved_repo, cfg)
        except OSError:
            moved = None  # unreadable: both roads
        package = repoconfig.entry_text(*(repoconfig.ADDED_ENTRY[s] for s in repoconfig.ENTRY_SLOTS), moved=moved)
        try:
            told, told_parts = await asyncio.to_thread(
                lambda: layers.told(package, "entry.md", root, layers.roots_of(org_here()[0], host_name()))
            )
        except layers.ListingError as e:
            raise HTTPException(409, str(e)) from None
        s = await call(
            "create",
            name=plan["name"],
            dir=plan["dir"],  # the team's checkout on its host (TD-1064); the badge stays keyed by `root`
            adapter="claude-code",
            profile=preset.profile or "",
            prompt="",  # started at the prompt: a role's brief is written for an unattended run (§4.9)
            unattended=False,
            **teams.gate_prompts(False),
            worktree=plan["name"],
            repo=plan["dir"],
            capabilities=[g for g in dict.fromkeys(preset.grants) if g in GRANTS],  # as New session ticks them
            lane=[],
            role=preset.name,
            review=review,
            context_bound=preset.bound_for(False),
            ledger=cfg.ledger,
            controllers=[plan["manager"]] if plan["manager"] else [],
            project=project,
            team=team,  # the badge, as the New session form's Team pick sets it; none without a team
            start_context=told,
            **({"start_parts": told_parts} if told_parts else {}),
            **({"host": away} if away else {}),  # routed to the team's host, as New session's Host pick is
            **_draft_of(body),
            # **Start session** on a part of *Entries to review* (§4.9f): the part is `session` once this lands
            **({"intake_part": str(body["intake_part"])} if body.get("intake_part") else {}),
            **_press_args(body),
        )
        words = str(body.get("words") or "").strip()  # the composer is the person's (§4.5a **Open a session**)
        text = entry_values(plan["repo"], plan["type"], priority, plan["ledger"])
        text = f"{text}\n\n{words}" if words else text
        if running := _still_running(s):  # its id is the operation's result, which the page waits for
            return {"ok": True, **running, "name": plan["name"], "text": text}
        return {"ok": True, "id": s["id"], "name": s.get("name") or plan["name"], "text": text}

    @app.post("/api/rank/move")
    async def api_rank_move(request: Request):
        """§4.5a *Queue page, Up next: grip / ⤒ ↑ ↓* and *Repo page: Technical debt cards* (TD-770):
        `{ids, prev, next, scope}` — the moved card's open members, the card it is placed beside, each a member's
        `<repo>#TD-n` (none: that side is not named), and the repo it moves in — to the home's `rank_move`, the
        person's (§4.4 *A move lands*, *A move names one card and a repo*). The Queue names the one card passed; a
        Repo page the neighbours among its own Up next cards (TD-901). The home refuses a move with no `scope`, and
        a home older than the page refuses a scoped one until the pair is promoted together. A
        refusal is a 400 in the home's words, which the page draws under the heading as it puts the card back."""
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        ids = [str(i) for i in (body.get("ids") or []) if i] if isinstance(body, dict) else []
        if not ids:
            raise HTTPException(400, "send {ids, prev, next}")
        scope = {"scope": str(body["scope"])} if body.get("scope") else {}
        got = await call("rank_move", ids=ids, prev=body.get("prev") or None, next=body.get("next") or None, **scope)
        return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})

    @app.post("/api/ledger/start")
    async def api_ledger_start(request: Request):  # noqa: C901 — TD-3731
        """§4.5a *Inbox row: ledger entry* → **Start session** / **Open session** (TD-676, built by
        TD-678): `{repo, id}` — the repo by its name, as the Add entry form names it — on an entry the
        home's repo facts sort *for you* (refused 409 in words once it is not). The person's own live
        session of the repo holding the entry — by its claim (`same_td`), by the name `td-<n>` (a start
        the tick has not yet derived a claim for) or by a `with-td-` name (`beside_td`), first by id —
        else another live record claiming it or named `td-<n>`, answers `{focus: <its id>}` and starts
        nothing: the Inbox road starts nothing beside a holder. Else one press, no form,
        as **Resume** is: the person's own **interactive** session on the repo's team, the role its
        `entries:` names for the entry's Type, its profile, grants and `review` as **Open a session**
        takes them, the team's live manager its controller, `lane` the id, in a new worktree and branch
        `td-<n>` under that name, its first prompt `work.md` filled (no `start_context`, no brief) —
        answering `{id}`. **When it cannot be silent it is not a guess**: no team, a team on another
        host, a name not free by Add entry's test (`entry_name_why`), a role or profile that does not
        resolve, or the create refused answers `{form, why}` — New session filled in
        (`ledger_start_form`) with the reason on it.

        **On a Queue card** (TD-909, built by TD-912; §4.5 screen 12 *Three verbs: Start session*): `card`, the
        card's id as the `queue` reading has it, widens the road — the entry must be open and the card's `start`
        now, in place of *for you* (409 in words otherwise); the person's own session on any of the card's
        entries answers `{focus}` (`card_session`); another holder of `start` refuses nothing — the session
        starts **beside** it (§4.5 screen 12 *Beside another holder*, TD-1984): its name, worktree and branch the
        first of `with-td-<n>`, `with-td-<n>-2` … `-9` that `entry_name_why` finds free (else the form, with the
        first's reason), no `lane`, and the prompt's holder sentence (`repoconfig.WORK_HELD`) naming the holder;
        `why_key` is the entry's — *yours*, *step*, *decision*, else *card* — and the prompt reads *from the Queue*.
        Either way the prompt names the card's ids, waits on me — its Decide and Do items (`waits_on_me`) — and
        the rest (`card_entries`); an entry on no card is the one it names.

        **Started from an item** (TD-1246, §4.5 screen 12): `item`, the item's id — `board:<key>`, `m-…` or
        `<repo>#TD-n` — beside `card`. A ledger item starts on its own entry, which must be one of the card's
        Decide or Do ledger entries or its `start` (409 otherwise); any other item on the card's `start`. The
        holder rules read the entry it starts on (`card_session`'s `on`): beside another holder the session starts
        beside it, as the header's does, never answering with its Focus. The prompt's first sentence names the item
        (`WORK_ITEM`).

        **The grouped steps** (TD-3497, §4.5 screen 12): `items`, `[{card, item}]`, one per line the box showed, in
        place of `card` and `item` — the road of one kept card's item on the first surviving line's archived entry
        (`steps_start`), the prompt naming the lines in order (`repoconfig.WORK_STEPS`).

        **Tell me more** (§4.9i, TD-4169): `tell` beside `card` and `item`, `id` the entry the item's question is
        about, whether or not it is the card's `start`; the item must still ask a question about it (409). The session
        is named `with-td-<n>` whether or not another holds the entry, so it claims nothing, has no controller, since
        a session with one cannot lift the person's gate (cadence §2.4.7), and its first words ask for the
        explanation and then the record of the answer.

        **Both presses are recorded** (`witness_press`), once the road answers with a session started or with the
        form filled in: `tell-me-more` for that button's question, else `start-session` for each question the press
        bears on — every one on the card pressed, or on no card the entry's own. **Open session** (`focus`) and a
        refusal record nothing.

        **One press per entry at a time** (TD-1984): once `ref` is settled the road holds `_START_LOCKS[qid(repo,
        ref)]` through the `create`, re-reading the records and meeting them again under it, so of two racing
        presses the second answers `{focus}` to the first's session."""
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        if not isinstance(body, dict):
            raise HTTPException(400, "send {repo, id}")
        repo, ref = str(body.get("repo") or ""), str(body.get("id") or "")
        card_id = str(body.get("card") or "")
        item = str(body.get("item") or "") if card_id else ""
        # the grouped steps' press (§4.5 screen 12 *The grouped steps*, TD-3497): `items`, a card and an item a line
        pairs = [
            (str(x.get("card") or ""), str(x.get("item") or ""))
            for x in (body.get("items") if isinstance(body.get("items"), list) else ())
            if isinstance(x, dict)
        ]
        if "items" in body:
            card_id = item = ""
        tell = bool(body.get("tell"))
        if tell and not (card_id and item):
            raise HTTPException(400, "send {repo, id, card, item} with tell")
        root = next((p for p in hosts.local_host().repos() if Path(p).expanduser().name == repo), None)
        if root is None:
            raise HTTPException(404, f"no registered repo is named {repo!r} — ao repo --all lists them")
        here = Path(root).expanduser().resolve()
        root = str(here)
        facts = next(
            (
                r
                for k, r in ((await call("repos")) or {}).items()
                if isinstance(r, dict) and Path(str(r.get("root") or k)).resolve() == here
            ),
            {},
        )
        entry = next(
            (
                e
                for e in (facts.get("ledger") or {}).get("entries") or ()
                if isinstance(e, dict) and same_td(e.get("id"), ref)
            ),
            None,
        )
        ref = str(entry["id"]) if entry is not None else ref  # the ledger's own spelling: a card's is `TD-009`
        queued: dict[str, Any] = {}  # the `queue` reading, which the prompt's card block is cut from too
        cards: list[dict[str, Any]] = []
        completed: list[dict[str, Any]] = []  # their ids and `types`: a kept card's item's road (TD-1618)
        origins: dict[str, str] = {}
        pr_refs: dict[str, str] = {}  # the entry each PR names, for a PR-only item (TD-1468)
        holds: list[Any] = []  # the live claims, for a stopped holder's row (TD-1468): the index the page drew
        with contextlib.suppress(HTTPException):  # an older home serves no `queue`: the prompt names the entry
            queued = (await call("queue", omit=["completed.entries", "completed.titles"])) or {}
            cards = [c for c in queued.get("cards") or [] if isinstance(c, dict)]
            completed = [c for c in queued.get("completed") or [] if isinstance(c, dict)]
            origins = queued.get("origins") or {}
            pr_refs = queued.get("pr_refs") or {}
            holds = queued.get("holds") or []
        reading = {"cards": cards, "completed": completed, "origins": origins, "pr_refs": pr_refs, "holds": holds}
        kept = None  # a kept card's press (§4.5 screen 12 *Three verbs: An item on a kept card*, TD-1618)
        steps: list[str] = []  # the grouped steps' surviving lines, in order (TD-3497)
        asked: tuple[str, str, str] | None = None  # **Tell me more**'s question (`question_of`, TD-4169)
        if "items" in body:
            records = await call("list")
            listed = [e for e in (facts.get("ledger") or {}).get("entries") or () if isinstance(e, dict)]
            ref, type_, steps, ids = await steps_start(h, records, reading, pairs, repo, listed)
            # one card of every listed entry, so the person's own session on any of them is opened, never a second
            kept = card = {"id": ids[0], "ids": ids}
            card_id, entry = ids[0], {"id": ref, "type": type_}
        elif card_id:
            card = next((c for c in cards if c.get("id") == card_id), None)
            kept = next((c for c in completed if c.get("id") == card_id), None) if card is None else None
            if kept is None and card is None and entry is None:
                kept = {}  # found nowhere while `id` is no open entry: the kept path, and its refusal
        if steps:
            pass
        elif tell:  # the item's question, read at the press: it starts on the entry asked about (§4.9i, TD-4169)
            records = await call("list")
            card = card if card is not None else kept
            got = {}
            if entry is not None and card:
                with contextlib.suppress(Exception):  # unread is refused below: a press never starts unchecked
                    got = (await card_mail(h, records, card_index(reading)))[1]
            here_q = qid(repo, ref)
            wants = card_wants((got.get("cards") or {}).get(card_id), "", False)
            asked = next((q for i, q in card_questions(wants) if i == item and q[2] == here_q), None)
            if asked is None:
                raise HTTPException(409, f"{item} no longer asks a question about {ref} — nothing was started")
            if kept is not None:  # a completed card's ids are archived: *waits on me* is its items
                kept, waits = card, waits_on_me([], wants)
        elif kept is not None:
            records = await call("list")
            ref, type_, waits = await kept_start(h, records, reading, kept, card_id, item, repo, ref)
            card, entry = kept, {"id": ref, "type": type_}
        elif card_id:  # a Queue card: the entry is the card's `start` now, not *for you*
            if card is None or entry is None:
                raise HTTPException(409, f"the card around {card_id} is no longer open — nothing was started")
            here_q = qid(repo, ref)
            if ITEM_REF.fullmatch(item):  # a ledger item: its own entry, one of the card's Decide or Do entries
                it_repo, _, it_ref = item.rpartition("#")
                if qid(it_repo or repo, it_ref) != here_q or (
                    here_q not in card_entries(card)[0] and card.get("start") != here_q
                ):
                    raise HTTPException(409, f"{item} is not an item of this card's to start on — nothing was started")
            elif card.get("start") != here_q:
                raise HTTPException(
                    409, f"{ref} is no longer the entry this card starts on ({card.get('start')}) — nothing was started"
                )
        else:
            if entry is None or entry.get("for_page") != "for-you":
                raise HTTPException(409, f"{ref} no longer waits on you in {repo}'s ledger — nothing was started")
            card = next((c for c in cards if qid(repo, ref) in sum(card_entries(c), [])), None)
        # one press per entry at a time (TD-1984): the records read afresh under the lock, so a racing press's session
        # is met — the person's own check, the name test and the `create` all inside it
        async with _START_LOCKS.setdefault(qid(repo, ref), asyncio.Lock()):
            if pending := _STARTING.get(qid(repo, ref)):  # a start still under way: wait on it, never a second
                if any(o.get("state") == "running" for o in (await call("ops", ids=[pending[0]]))["ops"]):
                    return {"ok": True, **pending[1]}
                del _STARTING[qid(repo, ref)]
            records = await call("list")
            sessions = as_sessions(records)
            held_by: dict[str, Any] = {}  # the holder beside which the session starts (`card_session`'s `other`)
            if card_id:
                met = card_session(card or {}, sessions, on=qid(repo, ref))
                if met["own"]:  # the person's own session by claim, name or lane: never a second one
                    return {"ok": True, "focus": met["own"]}
                held_by = dict(met["other"])
            mine, rest = card_entries(card) if card is not None and kept is None else ([qid(repo, ref)], [])
            mail: dict[str, Any] | None = None  # what is attached to the card, for its ids and its block
            walk = False  # the header's press on a card where two or more items count (TD-1340)
            if steps:  # the lines, in their order (TD-3497)
                mine, rest = steps, []
            elif kept is not None:  # every Decide and Do item of the kept card by its id; the rest none (TD-1618)
                mine, rest = waits, []
            elif card is not None:  # every Decide and Do item, by its id (§4.5 screen 12 *Started from an item*)
                with contextlib.suppress(Exception):  # unread, *waits on me* is the card's ledger entries
                    index = card_index(reading)
                    # the kept rows as they stand: a wait for another press's counts would take this one past its
                    # second (TD-4619), and the rows a press took away are held out of them whatever their counts
                    _ROWS_AT.set(None)
                    # with the card, so an *answered — waiting on <asker>* item counts as the page drew it (TD-1843)
                    read = (await card_mail(h, records, index, [card], raw=True, sessions=sessions))[1]
                    if not read.get("loading"):  # no rows built yet is unread too: never a card with no item
                        mail = read
                        wants = card_wants((mail.get("cards") or {}).get(str(card.get("id"))), "", False)
                        draw_wants(wants)  # each item's Start session read: `items_n` counts its `starts`
                        mine = waits_on_me(mine, wants)
                        # counted afresh at the press, whatever the page drew: with two or more the walk sentence, and
                        # *waits on me* leaves out an entry *answered — waiting on <asker>*, which waits on its asker
                        if card_id and not item and items_n(wants) >= 2:
                            walk, mine = True, walk_mine(mine, wants)
                if item and not ITEM_REF.fullmatch(item) and item not in mine:  # the item pressed, read or not
                    mine.append(item)
            name = ref.lower()  # cadence's work-branch shape: the tick derives the claim from it (§4.8)
            live = [s for s in records if not is_ended(s) and s.get("repo") and Path(str(s["repo"])).resolve() == here]
            if not card_id:  # the Inbox road: **Open session**, and a second press before the tick — never a second one
                by_id = sorted(live, key=lambda s: str(s.get("id")))
                claims = [s for s in by_id if claim_on(s, ref) is not None]
                # the person's own first, by claim, by `td-<n>` or by a `with-td-` name, by id; then the holder
                # (TD-1984)
                holder = next(
                    (
                        s
                        for s in by_id
                        if not s.get("unattended")
                        and (s in claims or s.get("name") == name or beside_td(s.get("name"), ref))
                    ),
                    None,
                )
                holder = (
                    holder or (claims[0] if claims else None) or next((s for s in live if s.get("name") == name), None)
                )
                if holder is not None:
                    return {"ok": True, "focus": holder["id"]}
            # beside another holder (§4.5 screen 12 *Beside another holder*, TD-1984): the first free of the nine
            # `with-td-` names, tested before every `form()` return so each form names it, and no lane; with all nine
            # taken the form names the first, with its reason
            lane, name_why = ref, None
            if held_by or tell:  # **Tell me more** holds nothing, whether or not another does (§4.9i, TD-4169)
                names = [f"with-{name}", *(f"with-{name}-{k}" for k in range(2, 10))]
                whys: list[str] = []
                for n_ in names:
                    if not (w := await entry_name_why(root, n_)):
                        break
                    whys.append(w)
                name, name_why = (names[len(whys)], "") if len(whys) < len(names) else (names[0], whys[0])
                lane = ""
            type_ = str(entry.get("type") or "")
            type_ = type_ if type_ in orgmod.ENTRY_TYPES else orgmod.ENTRY_TYPES[0]
            if kept is not None:  # an archived entry: neither the person's nor held by their decision
                why_key = "card"
            else:
                mine_kind = ledger_mod.item_kind(entry)  # an old repo's gate, a moved one's record (§4.4b)
                if ledger_mod.is_person_owner(entry.get("owner")) and not (entry.get("moved") and mine_kind):
                    why_key = "yours"
                elif mine_kind == "owner":
                    why_key = "step"
                elif mine_kind == "decision" or not card_id:
                    why_key = "decision"
                else:
                    why_key = "card"
            org, _notes = await asyncio.to_thread(org_here)
            # a switched team services its setting's repo with no file defining it (§4.9d, TD-2584): after the
            # cut-over the press starts on it, `plain` and with no controller where no definition names it
            said = uiconf.switched_teams()
            team = repo_teams(org, host_name(), said).get(root, "")
            role = await asyncio.to_thread(entry_role, org, team, type_)
            manager, ledger, cfg_why = "", repoconfig.DEFAULT_LEDGER, ""
            try:
                cfg = await asyncio.to_thread(repoconfig.discover, root)
                ledger = cfg.ledger
            except ValueError as e:
                cfg, cfg_why = None, str(e).strip('"')
            # the person's own `work.md` additions follow the package's (§4.8 *The person's own additions*, TD-1016);
            # a listing that fails is said in the form's words, as any other refusal of the press
            try:
                added, added_why = (
                    await asyncio.to_thread(layers.addition, "work.md", root, layers.roots_of(org, host_name())),
                    "",
                )
            except layers.ListingError as e:
                added, added_why = "", str(e)
            work = {
                "added": added,
                "where": "Queue" if card_id else "Inbox",
                # an entry *waiting, then yours* ends *— asked once TD-n closes* (TD-1926)
                "mine": asked_once(mine, card) if card is not None and kept is None else mine,
                "rest": rest,
                "item": item,
                "walk": walk,
                "kept": kept is not None,
                "steps": steps,
                "held": held_by,  # the holder sentence, on the form road's prompt too (TD-1984)
                "tell": item if tell else "",
            }
            # card-less: every `form()` below keeps it, since the form road's prompt travels in a URL (TD-1903)
            prompt = repoconfig.work_text(ref, repo, ledger, why_key, **work)
            t = org.teams.get(team) if team else None
            # the host the team runs on: a switched team's setting's (§4.9d, TD-2584), a defined one's over its file's
            thost = (uiconf.switched_host(team) if team in said else "") or (t.host if t is not None else "")
            thost = thost or host_name()
            if t is not None:
                mid = teams.manager_id(org, t, thost, host_name())
                manager = mid if mid in {s["id"] for s in teamrun.live(records)} else ""
            if tell:  # no controller: the session records the person's answer, which one would refuse it (§4.9i)
                manager = ""

            async def recorded() -> None:
                """The press, witnessed once the road has a session to show or a form filled in (§4.9i *Tell me
                more*, TD-4169): `tell-me-more` for the button's question, else `start-session` for each question
                the press bears on."""
                if asked is not None:
                    pressed = [("tell-me-more", asked)]
                else:
                    on = [p[0] for p in pairs] if steps else [card_id] if card_id else []
                    qs: list[tuple[str, str, str]] = []
                    if on:
                        got = mail
                        if got is None:  # the kept and grouped roads keep no reading of their own
                            with contextlib.suppress(Exception):
                                got = (await card_mail(h, records, card_index(reading)))[1]
                        if got is None or got.get("loading"):
                            log.info("start session on %s: the cards' mail is unread, so no question is counted", ref)
                        else:
                            for c in dict.fromkeys(on):
                                wants = card_wants((got.get("cards") or {}).get(c), "", False)
                                qs += [q for _, q in card_questions(wants)]
                    elif entry_asks(entry):
                        qs = [("entry", f"{repo}:{ref}", qid(repo, ref))]
                    pressed = [("start-session", q) for q in qs]
                for word, (kind, at) in dict.fromkeys((w, (q[0], q[1])) for w, q in pressed):
                    await press_witnessed(call, word, f"{kind} {at} -")

            async def form(why: str, role_: str = role) -> JSONResponse:
                url = ledger_start_form(root, name, lane, team, role_, manager, prompt, why, tell)
                await recorded()
                return JSONResponse({"ok": False, "form": url, "why": why})

            if t is None and team not in said:  # the form's *Interactive*, not `plain`: a role pick there is a team's
                return await form(f"no team services {repo}: pick one, or start the session with no team", "")
            if thost != host_name():
                return await form(f"{team} runs on {thost}: this press does not cross the link")
            if cfg is None:
                return await form(cfg_why)
            if added_why:
                return await form(added_why)
            if why := (name_why if name_why is not None else await entry_name_why(root, name)):
                return await form(why)
            try:
                preset = repoconfig.resolve_role(cfg, role, org.roles)
            except (KeyError, ValueError) as e:
                return await form(f"the role {role} does not resolve here: {str(e).strip(chr(34))}", "")
            profs, _default = profiles_mod.load()
            if preset.profile and preset.profile not in profs:
                return await form(f"the role {preset.name} names the profile {preset.profile}, which is not defined")
            review = await asyncio.to_thread(role_review, preset)
            got = await asyncio.to_thread(team_reader, team, root, None, preset.name)
            if got.get("flow") or review is None:  # as **Open a session** takes it
                review = got["review"]
            # the `project` badge, as New session's (§4.9, TD-1043): the badge alone, not the Project block
            project, _block = await asyncio.to_thread(teams.reach_block, org, root, host_name())
            # the card as `ao card` prints it under a pane, never on a kept card (§4.5 screen 12, TD-1903), cut from
            # the readings this press already made: a second `queue`, `list` and `card_mail` for it took the press
            # past its second (TD-4619). No card cut, or a mail read that failed or found no rows built yet, leaves
            # it out and never refuses the press — `sent`, never `prompt`, which `form()` reads when the create is
            # refused below
            card_ref = str(card.get("id") or "") if card is not None and kept is None else ""
            sent = prompt
            with contextlib.suppress(Exception):
                cut = None
                if card_ref and mail is not None:
                    cut = card_view(queued, mail, card_ref, datetime.now(UTC), sessions, words=False)
                if isinstance(cut, dict) and isinstance(cut.get("card"), dict):
                    block = cardtext.card_block(json.loads(json.dumps(cut, default=str)), card_ref)
                    sent = repoconfig.work_text(ref, repo, ledger, why_key, card=block, **work)
            try:
                s = await call(
                    "create",
                    name=name,
                    dir=root,
                    adapter="claude-code",
                    profile=preset.profile or "",
                    prompt=sent,  # the opening prompt, never the role's brief (§4.9)
                    unattended=False,
                    **teams.gate_prompts(False),
                    worktree=name,
                    repo=root,
                    capabilities=[g for g in dict.fromkeys(preset.grants) if g in GRANTS],
                    lane=[lane] if lane else [],  # none beside a holder (TD-1984)
                    role=preset.name,
                    review=review,
                    context_bound=preset.bound_for(False),
                    ledger=cfg.ledger,
                    controllers=[manager] if manager else [],
                    project=project,
                    team=team,
                    **_press_args(body),
                )
            except HTTPException as e:
                return await form(str(e.detail).strip('"') or "the host agent refused the start")
            if running := _still_running(s):
                url = ledger_start_form(root, name, lane, team, role, manager, prompt, "", tell)
                got = {**running, "name": name, "form_on_fail": url}
                _STARTING[qid(repo, ref)] = (running["op"], got)
                await recorded()  # it ends in a session or in the form: either is recorded
                return {"ok": True, **got}
            await recorded()
            return {"ok": True, "id": s["id"], "name": s.get("name") or name}


def _sessions_routes(app: FastAPI, h: SimpleNamespace) -> None:  # noqa: C901 — whole: it only registers this page's routes, and each of them is counted by itself
    """A session's own controls and reads: resume, the card's actions, its inbox, the list."""
    call, seats_of = h.call, h.seats_of

    # -- actions (every control in design §4.5a that exists in phase 1) --------------------------

    @app.post("/api/sessions/{sid}/resume")
    async def resume_session(sid: str, request: Request):
        """design §4.5a **Focus (exited / closed)** → **Resume**, and **Inbox row: state** →
        **Reopen and push** (TD-081 step 2): *a resume option that requires no input from me*.

        One press, no form: a `create` carrying the record's own name, so the name check answers
        `supersede` and the resumed session takes the bare name and the record's id in place, with
        its mail (§4.10, built by step 1). It is a person's act from the page — **caller-less**, no
        attenuation (§4.8 create rule) — and the session it starts is **attended**, whatever the
        record was.

        **When it cannot be silent it is not a guess.** What the record itself settles is answered
        here; everything else is the agent's own refusal, and either way the answer is the same:
        the filled-in form, with the reason on it, for the person to finish by hand. The client
        follows `form`; nothing is created behind their back and nothing is guessed at."""
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        rec = await call("get", id=sid)
        # **Resume with changes…** asks for the form outright and creates nothing (§4.5a).
        if body.get("form"):
            return JSONResponse({"ok": True, "form": resume_form_url(rec)})
        if why := resume_blocked(rec):
            return JSONResponse({"ok": False, "form": resume_form_url(rec, why), "why": why})
        # *Reopen and push* is the same press with a first prompt **the page wrote** — fixed text
        # in the source, never anything a session said (§4.2, TD-071 item 8).
        prompt = await asyncio.to_thread(reopen_prompt, rec) if body.get("push") else ""
        try:
            new = await call("create", **resume_create(rec, prompt=prompt), **_press_args(body))
        except HTTPException as e:
            why = str(e.detail).strip('"') or "the host agent refused the resume"
            return JSONResponse({"ok": False, "form": resume_form_url(rec, why), "why": why})
        if running := _still_running(new):  # a failure after this is the page's to take to the form
            return JSONResponse({"ok": True, **running, "form_on_fail": resume_form_url(rec)})
        return JSONResponse({"ok": True, "id": new["id"]})

    @app.get("/api/sessions/{sid}/switch_profile")
    async def switch_profile_choices(sid: str):
        """design §4.5a **card: Switch profile…** (TD-2841): the dialog's list, `{choices, why}`, and the refusal the
        press would meet (`blocked`), read when the dialog opens."""
        rec = await call("get", id=sid)
        return JSONResponse({**await switch_choices(call, rec), "blocked": switch_blocked(rec)})

    @app.post("/api/sessions/{sid}/switch_profile")
    async def switch_profile(sid: str, request: Request):
        """design §4.5a **card: Switch profile…** (§4.3 *The limit dialog*, TD-2841): a `limited` session re-launched
        under the picked profile, its conversation carried over. A person's act from the page, as **Resume** is: the
        record is read again and refused, touching nothing, when it is no longer `limited`, holds no conversation id,
        or the pick is not among its choices (its own among them); then the process is killed, the worktree kept,
        and the one-press Resume's create (`resume_create`) made under the pick — the same name, so the same record
        and its mail, `--resume` its `adapter_id`, attended. A create the agent refuses after the kill answers with
        Resume with changes…'s form, the pick filled in and the agent's words on it: the record is `exited` by then,
        and the form starts it again."""
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        pick = str((body or {}).get("profile") or "").strip()
        rec = await call("get", id=sid)
        if why := switch_blocked(rec):
            raise HTTPException(409, why)
        got = await switch_choices(call, rec)
        choice = next((c for c in got["choices"] if c["key"] == pick), None)
        if choice is None:
            raise HTTPException(
                409,
                f"{pick or 'nothing'} is not a profile this session can move to"
                + (f": {got['why']}" if got["why"] else ""),
            )
        await call("kill", id=sid)
        rec = await call("get", id=sid)
        params = resume_create(rec)
        if choice["login"]:
            params.update(login=choice["key"], adapter=choice["key"].rpartition(":")[0], profile="")
        else:
            params["profile"] = choice["key"]
        try:
            new = await call("create", **params)
        except HTTPException as e:
            why = str(e.detail).strip('"') or "the host agent refused the start"
            moved = {**rec, "profile": choice["key"].rpartition(":")[2] if choice["login"] else choice["key"]}
            form = resume_form_url(moved, f"killed, but not started under {choice['key']}: {why}")
            if choice["login"]:
                form += "&" + urlencode({"login": choice["key"]})
            return JSONResponse({"ok": False, "form": form, "why": why})
        return JSONResponse({"ok": True, "id": new["id"], "profile": choice["key"]})

    @app.post("/api/sessions/{sid}/attach")
    async def attach_file(
        sid: str,
        file: UploadFile | None = None,
        upload: str = Form(""),
        offset: int = Form(0),
        total: int | None = Form(None),
        cancel: str = Form(""),
    ):
        """design §4.5a *Focus composer* **Attach** / drop / paste (§4.4 *Attachment drop*, TD-002), in
        pieces (TD-478): one piece of one file, multipart, handed to the host agent's `attach` — a
        person's act — with the form's `upload`, `offset` and `total`. The first piece carries the
        file's name and `total` and is answered `{upload, bytes}` when more follow; every later piece
        names the `upload` and its `offset`; the piece that makes `total` is answered `{path}`, which
        the page inserts into the composer, sending nothing. `cancel` with the `upload` deletes its
        `.part`. A piece past `paths.ATTACH_PIECE_BYTES` is refused here (413) before the host agent is
        asked; the file's bound, `person.attach.max`, is the host agent's, in its words. One piece is
        read, never the file."""
        return JSONResponse(await attach_piece(call, {"id": sid}, file, upload, offset, total, cancel))

    @app.post("/api/sessions/{sid}/paths")
    async def pane_paths(sid: str, request: Request):
        """design §4.5a *Focus pane: a path is a link* (§4.6, TD-501): the runs one row of the pane
        names, handed to the `paths` read on the record's host — a node's through `read` — and its
        answer back, `{paths: {run: path | null}}`. A read, gated by nobody beyond the UI's own (§9
        invariant 11); its refusals are the host agent's, as the transcript route's are."""
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        return JSONResponse(await call("paths", id=sid, runs=body.get("runs")))

    @app.post("/api/paths")
    async def item_paths(request: Request):
        """design §4.5a **a path is a link** on an Inbox row, the message page, a Queue card's item and
        a Repo page row (§4.6 *A path in the Inbox and the Queue is a link too*, TD-1108): `{runs, ctx}`
        answered `{label, file, wait, paths, refused}` by `paths_for`. A read, gated by nobody beyond
        the UI's own (§9 invariant 11)."""
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        return JSONResponse(await paths_for(call, body if isinstance(body, dict) else {}))

    @app.get("/api/sessions/{sid}/git_files")
    async def git_files(sid: str, pick: str = "tree"):
        """design §4.5a *Focus side panel, Git card: the pick* (§4.2 *The Git card's pick*, TD-856): the
        record's newest ten commits and the files of `pick` — `tree`, a sha of the ten, or `session` —
        through the `git_files` read on the record's host, a node's through `read`. A read, gated by
        nobody beyond the UI's own (§9 invariant 11); its refusals are the host agent's, in its words."""
        return JSONResponse(await call("git_files", id=sid, pick=pick))

    @app.post("/api/sessions/{sid}/{action}")
    async def action(sid: str, action: str, request: Request):  # noqa: C901 — TD-3731
        if action not in SESSION_ACTIONS:  # each action named, so every press is in `HOLDS`, `NO_WAIT` or `WAITS`
            raise HTTPException(404, f"no action {action}")
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        if action in ("allow", "deny"):
            s = await call("get", id=sid)
            if s.get("permission_channel") is False:  # §4.3 *Permissions: no channel* (TD-785)
                raise HTTPException(409, "this tool has no permission channel: answer it in the terminal")
            # the entry the pressed line names, else the newest permission entry (§4.2, TD-950)
            pend = permission_entry(s, str(body.get("call") or "") or None)
            if pend is None:
                raise HTTPException(409, "no pending permission (answered, timed out, or in the terminal)")
            await call("decide", id=sid, tool_use_id=pend["tool_use_id"], behavior=action, reason=body.get("reason"))
        elif action == "kill":
            await call("kill", id=sid)
        elif action == "close":
            if running := _still_running(await call("close", id=sid, **_press_args(body))):
                return JSONResponse({"ok": True, **running})
        elif action == "restart":
            # design §4.5a **Restart** on the Inbox restart row and the card's *more ▾* (§6 rule 2 *A
            # person's restart*, TD-250): the RPC is a person's alone and makes every refusal before
            # it touches anything, so its words are the toast and the row stands
            s = await call("restart", id=sid)
            # a seat at its fill ceiling comes back as itself, cleared, and the toast says so (TD-1422)
            seat = (s.get("name") or s.get("id") or sid) if s.get("seat") is not None else None
            # the press is a look as any card control is (§4.2 *Unseen*, TD-2568): after a replay it finds the
            # new record, which has ended no turn, and on a seat cleared at its ceiling it records its turn
            with contextlib.suppress(HTTPException):
                await call("seen", id=sid)
            return JSONResponse(
                {"ok": True, "id": s.get("id") or sid, "unattended": bool(s.get("unattended")), "seat": seat}
            )
        elif action == "send":
            # the page's key (design §4.10 *A send lands once*, TD-806): a repeat answers as the first
            await call("send", id=sid, text=body.get("text", ""), key=body.get("key"))
        elif action == "wrapup":
            await call("send", id=sid, text=WRAPUP_PROMPT, wrapup=True, key=body.get("key"))
        elif action == "mode":
            on = bool(body.get("unattended"))
            via = body.get("via") if isinstance(body.get("via"), str) else None  # the press's control (TD-1439)
            s = await call("set_mode", id=sid, unattended=on, via=via, **teams.gate_prompts(on))  # §6's two texts
            due = instant(s.get("run_until"))
            if s.get("unattended") and due is not None and due <= datetime.now(UTC):
                # **Hand back** (design §4.5a, TD-096): a stop time that fell due while the person held
                # the session is not a deadline any more — the resume's rule — and nothing acted on it
                # while it was interactive, so handing back must not kill it on the next tick. One
                # still ahead stays.
                s = await call("set_stop", id=sid, run_until=None)  # the answer's stop time is the cleared one
            with contextlib.suppress(HTTPException):
                await call("seen", id=sid)  # acting on a card counts as looking at it (TD-017)
            # the record's mode as the home now holds it — a node's, once the node took it — so the pressing page
            # draws it at the answer, not when its events stream catches up (§4.5 *Focus watches*, TD-2444); the
            # fleet the stream keeps names a lead in the mode line, and reads nothing from the agent
            run = getattr(getattr(h, "fan", None), "run", None)
            known = (getattr(run.state, "known", None) if run is not None else None) or {}
            v = view(s, [*known.values()] or [s], fleet_known=bool(known))
            return JSONResponse({"ok": True, "mode": mode_part(v)})
        elif action == "keys":
            await call("keys", id=sid, keys=list(body.get("keys") or []))
        elif action == "shell-here":
            # §4.5a *Focus: Open shell here*, **One shell per session, reopened** (TD-810): the name the
            # create would take is checked first, with exactly what the create sends — on the session's
            # host, so a node session's shell is made on its node in its directory
            s = await call("get", id=sid)
            name = f"{s['name']}-shell"
            where = {"host": s["host"]} if s.get("host") and s["host"] != host_name() else {}

            async def own_shell() -> dict[str, Any] | None:
                """The person's own live shell holding the name; None when nothing live holds it; a
                409 naming why for a live holder that is not one."""
                v = await call("name_check", dir=s["dir"], name=name, **where)
                if v.get("verdict") != "live":
                    return None  # free, or an exited or closed holder `create` supersedes
                if not v.get("holder") or v.get("holder_state") == "unrecorded":
                    raise HTTPException(409, v.get("message") or f"{name} is running")
                rec = await call("get", id=v["holder"])
                if why := not_own_shell(rec, name, s["dir"]):
                    raise HTTPException(409, why)
                return rec

            held = await own_shell()
            if held is None:
                try:
                    # the member's badge, and nothing else of its team's (TD-821): drawn on the team the
                    # person pressed it on, still the person's own shell — no controllers, no role
                    badge = {k: s[k] for k in ("team", "project") if s.get(k)}
                    new = await call("create", name=name, dir=s["dir"], adapter="shell", **badge, **where)
                except HTTPException as refused:
                    # a second press racing this one took the name between the check and the create:
                    # both land on its shell; any other refusal is the create's own, unchanged
                    try:
                        held = await own_shell()
                    except HTTPException:
                        held = None
                    if held is None:
                        raise refused from None
            with contextlib.suppress(HTTPException):
                await call("seen", id=sid)  # acted on this card too (TD-017)
            if held is not None:
                return JSONResponse({"ok": True, "id": held["id"], "reused": True})
            return JSONResponse({"ok": True, "id": new["id"]})
        elif action == "drop":
            # design §4.5a Focus **Reports** → Drop: the person let a claim go, and the record says
            # so rather than losing it — a declaration, so the tick's derived entry cannot undo it.
            ref = str(body.get("ref") or "").strip()
            if not ref:
                raise HTTPException(400, "drop needs the reference to drop")
            # TD-150 slice 2 (§4.5a *Reports*): not while a PR from that claim is open — the claim
            # in review is the one a person reading the panel must not let go (TD-143)
            s = await call("get", id=sid)
            pr = review_pr(s.get("progress") or [], ref)
            if pr:
                # the record cannot yet say whether that PR is still open (slice 3 brings its state),
                # so the refusal says what ends it either way
                raise HTTPException(
                    409,
                    f"{ref} is in review as PR #{pr}: a claim with a PR is not dropped — it ends when the "
                    "session reports it done or dropped, once the PR is merged or closed",
                )
            await call("progress", id=sid, ref=ref, status="dropped", why=body.get("why") or "dropped from Focus")
        elif action == "start":
            # design §4.5a **starts** note on Focus and the banner's / `more ▾`'s **Start now** (§6
            # *Start time*, TD-152): `now`, or a time as `ao at` takes it; the agent refuses a
            # record that already started, in its own words
            when = str(body.get("at") or "now").strip()
            try:
                at = "now" if when.lower() == "now" else clistop(when, "start time")
            except AgentError as e:
                raise HTTPException(400, str(e)) from None
            s = await call("set_start", id=sid, start_at=at)
            return JSONResponse({"ok": True, "start_note": start_note(s), "start_at": s.get("start_at")})
        elif action == "stop":
            # design §4.5a Focus header **stops** badge → click to edit (§6, TD-026). The stop time
            # was settable at New session and from `ao until` and nowhere else, so a person who set
            # `+8h` and wanted another hour had to reach for the CLI. An empty time clears it, which
            # is the decision to let a session run on, made out loud rather than by restarting it.
            when = str(body.get("until") or "").strip()
            try:
                run_until = clistop(when) if when else None
            except AgentError as e:
                raise HTTPException(400, str(e)) from None
            s = await call("set_stop", id=sid, run_until=run_until, wrapup_prompt=WRAPUP_PROMPT if run_until else None)
            with contextlib.suppress(HTTPException):
                await call("seen", id=sid)
            return JSONResponse({"ok": True, "stop_note": stop_note(s), "run_until": s.get("run_until")})
        elif action == "grants":
            s = await call("set_grants", id=sid, add=_str_list(body, "add"), remove=_str_list(body, "remove"))
            with contextlib.suppress(HTTPException):
                await call("seen", id=sid)
            return JSONResponse({"ok": True, "capabilities": s.get("capabilities") or []})
        elif action == "controllers":
            # design §4.5a Focus **controllers** chip (§4.8, TD-036). The UI calls with no `caller`,
            # so it acts as the person it is: the agent's own rules still decide what is allowed.
            # A typed *name* is resolved to an id first — the agent stores whatever it is given and
            # a name would sit in the list forever as a controller that can never act (review).
            fleet = await call("list")
            s = await call(
                "set_controllers",
                id=sid,
                add=[_as_session_id(c, fleet) for c in _str_list(body, "add")],
                remove=[_as_session_id(c, fleet, must_exist=False) for c in _str_list(body, "remove")],
            )
            with contextlib.suppress(HTTPException):
                await call("seen", id=sid)
            return JSONResponse({"ok": True, "controllers": s.get("controllers") or []})
        elif action in ("message", "reply"):
            # design §4.5a **Message** (card `more ▾`, Focus header) and Focus Inbox **Reply**
            # (§4.10): mail, not a send — nothing is typed into any pane. The UI calls with no
            # `caller`, so `from` is the person and the message gate lets it through. A reply names
            # the entry it answers and no addressee: the agent addresses it to that entry's sender.
            text = str(body.get("text") or "")
            if action == "reply":
                ref = str(body.get("reply_to") or "").strip()
                if not ref:
                    raise HTTPException(400, "a reply names the entry it answers")
                got = await call("msg", text=text, kind="reply", reply_to=ref)
            else:
                kind = str(body.get("kind") or "note")
                if kind not in ("note", "ask"):
                    raise HTTPException(400, "a person's Message is a note or an ask")
                about = str(body.get("about") or "").strip() or None
                got = await call("msg", to=[sid], text=text, kind=kind, about=about)
            with contextlib.suppress(HTTPException):
                await call("seen", id=sid)
            return JSONResponse({"ok": True, "id": got["entry"]["id"], "delivered": got["delivered"]})
        elif action == "unmail":
            # design §4.5a Focus **Inbox** → delete (§4.10 lifecycle: a person's hand): this
            # session's copy only; the sender keeps its own.
            ref = str(body.get("msg") or "").strip()
            if not ref:
                raise HTTPException(400, "delete needs the entry's id")
            await call("inbox_delete", id=sid, msg=ref)
        elif action == "remove":
            await call("remove", id=sid)
        elif action == "seen":
            pass  # the mark below is the whole action (a visible Focus sends it while its record is unseen)
        else:
            raise HTTPException(404, f"no action {action}")
        if action != "remove":
            with contextlib.suppress(HTTPException):
                await call("seen", id=sid)  # acting on a card counts as looking at it (TD-017)
        return JSONResponse({"ok": True})

    @app.get("/api/sessions/{sid}/inbox")
    async def api_inbox(sid: str, request: Request, sent: bool = False):
        """design §4.5a Focus side panel **Inbox** (§4.10 "A bounded body"): bodies never ride the
        pushed record, so the panel fetches them here. No caller — a person's read, which sets no
        `read_at`, because a person is not the session. Each sender gets its name beside its id,
        and its text the two halves the Inbox row draws (`shaped`, TD-138): the panel folds the
        same way, from the same renderer, and composes no markup of its own from a session's text.

        `?sent=1` is the **Sent** card's read (§4.5a *Focus side panel: Sent*, TD-1409): the
        session's outbox through `inbox` with `sent`, a person's read of any session's, each entry
        with its recipients' names, and a closed question's `answered_by` — the name of whoever
        sent the reply that closed it, read from this session's own inbox, where that reply sits."""
        if sent:
            return await _sent_read(sid, request)
        repos_omit(REPOS_OMIT_INBOX)
        # asked at once, none waiting on another (§4.5 *Page loads*, TD-3917)
        got, fleet, roots = await asyncio.gather(call("inbox", id=sid), h.mail_records(), h.repo_roots())
        names = {o.get("id"): o.get("name") or o.get("id") for o in fleet}
        records = {o.get("id"): o for o in fleet}
        origin = page_origin(request)
        text_repos(got["entries"], fleet, roots)  # §4.10 *The text's own repo* (TD-2428)
        for e in got["entries"]:
            e["from_name"] = "person" if e["from"] == "person" else names.get(e["from"], e["from"])
            e["closed_words"] = mail.closed_words(e, sender=e["from_name"])  # the pages draw what they are sent
            # the Reply dialog's line (§4.10 *When it is read*, TD-168): a reply reads as a note does
            e["reply_when"] = str(((records.get(e["from"]) or {}).get("read_when") or {}).get("note") or "")
            s = shaped(e.get("text"), origin, e["text_repo"])
            e["lead_html"], e["rest_html"] = str(s["lead"]), str(s["rest"])
        return got

    async def _sent_read(sid: str, request: Request) -> dict[str, Any]:
        repos_omit(REPOS_OMIT_INBOX)
        got, mine, fleet, roots = await asyncio.gather(
            call("inbox", id=sid, sent=True), call("inbox", id=sid), h.mail_records(), h.repo_roots()
        )
        names = {o.get("id"): o.get("name") or o.get("id") for o in fleet}
        name = lambda who: "person" if who == "person" else names.get(who, who)  # noqa: E731
        repliers = {e["id"]: e["from"] for e in mine.get("entries") or ()}  # the replies sit in its own inbox
        origin = page_origin(request)
        text_repos(got["entries"], fleet, roots)
        for e in got["entries"]:
            e["to_names"] = [name(x) for x in e.get("to") or ()]
            by = repliers.get(e.get("closed_by") or "")
            e["answered_by"] = name(by) if by else None
            e["closed_words"] = mail.closed_words(e, sent=True, replier=e["answered_by"] or "")
            s = shaped(e.get("text"), origin, e["text_repo"])
            e["lead_html"], e["rest_html"] = str(s["lead"]), str(s["rest"])
            # the card draws the entry's own subject, so that is the line compared (§4.5a **subject**, TD-4043)
            e["subject_is_lead"] = subject_is_lead(e, str(e.get("subject") or ""))
        return got

    @app.get("/api/sessions")
    async def api_sessions():
        repos_omit(REPOS_OMIT_PAGE)
        sessions = await call("list")
        icons = await role_icons(sessions)
        seats = await seats_of(sessions)
        # the readings too, so the PR's mark on a report survives Focus's Members refresh (TD-193)
        repos = (await h.repo_facts())[0]
        waits = await h.person_waits()
        return [view(s, sessions, icons=icons, seats=seats, repos=repos, waits=waits) for s in sessions]


def _first_shape_gone() -> None:
    """Refuse a first-shape team control after the cut-over (§4.9e *What decides which shape runs*)."""
    if teamstore.first_shape_off():
        raise HTTPException(409, teamstore.GONE)


def _team_http(e: Exception) -> HTTPException:
    """One mapping for every way a start or a stop can fail, so the strip reports the agent's
    own message the way every other control does — a toast (design §4.5 "Errors"); New session's member
    start (TD-1167) answers its refusal so."""
    if isinstance(e, AgentUnavailable):
        return HTTPException(503, f"host agent unreachable: {e}")
    if isinstance(e, teamrun.PartialStart):
        # The created sessions are running on the brief, so a stale-brief warning belongs on
        # this path most of all (review of PR #139). `detail` is what the toast renders.
        warnings = " · ".join([*e.plan.warnings, *e.plan.notes])
        return HTTPException(409, f"{e}{' — ' + warnings if warnings else ''}")
    return HTTPException(400, str(e).strip('"'))


def _teams_routes(app: FastAPI, h: SimpleNamespace) -> None:  # noqa: C901 — whole: it only registers this page's routes, and each of them is counted by itself
    """Teams: the list, Start, and Stop / Wind down (design §4.9, §4.9a)."""
    call = h.call

    # -- the Teams strip (design §4.5a Sessions **Teams** strip, §4.9) --------------------------------
    # Start and Stop are `shiftlead.teamrun`'s, the sequence `ao team start|stop` runs: every
    # pre-flight check before any create, and the wrap-up order on the way down. The runner blocks
    # (it waits on states), so it goes to a worker thread and the event loop stays free.

    background: set[asyncio.Task[Any]] = set()  # strong refs: a bare create_task may be collected
    stopping_leads: set[str] = set()  # teams whose lead-stop is already in flight: one per team
    stop_errors: dict[str, str] = {}  # a background lead-stop that failed, until the strip reports it

    def _lead_stopped(team: str, lead: str) -> Any:
        """What becomes of the background half of a stop. A task whose exception nobody retrieves is
        a silent failure path, and §4.5 "Errors" says there is none here — so the outcome is logged
        either way, and a failure is kept for the strip to report on its next refresh, which is the
        only channel a request that has already returned still has (review of PR #124)."""

        def done(task: asyncio.Task[Any]) -> None:
            background.discard(task)
            stopping_leads.discard(team)
            if task.cancelled():
                log.warning("team %s: stopping its lead %s was cancelled", team, lead)
                stop_errors[team] = f"stopping {lead} was cancelled"
                return
            err = task.exception()
            if err is None:
                log.info("team %s: lead %s stopped", team, lead)
                stop_errors.pop(team, None)
                return
            log.error("team %s: stopping its lead %s failed: %s", team, lead, err)
            stop_errors[team] = f"{lead} did not stop: {str(err).strip(chr(34))}"

        return done

    async def _team_mark(name: str, started: bool, body: Mapping[str, Any]) -> JSONResponse:
        """Start and Wind down after the cut-over (§4.9d *Start and Wind down*, TD-2065): the team's started mark set
        or cleared at the home (`team_mark`), as `ao team start|stop` does; no session is started or ended here."""
        got = await call("team_mark", team=name, started=started, **_press_args(body))
        if running := _still_running(got):  # the marks are read again as its end is told (`_marks_after_ops`)
            return JSONResponse(running)
        await h.home_reading(fresh=True)  # the marks the next delta's headers are drawn by
        return JSONResponse({"ok": True, "team": name, "sessions": [], "text": got.get("change") or ""})

    @app.get("/api/teams")
    async def api_teams():
        v = teams_view(await call("list"))
        for row in v.get("teams", []):
            if row["name"] in stopping_leads:
                row["stopping"] = True
            failed = stop_errors.pop(row["name"], None)  # reported once, then forgotten
            if failed:
                row["error"] = failed
        return v

    @app.get("/api/teams/{name}/lanes")
    async def api_team_lanes(name: str):
        """What every lane the start creates holds before it (§4.5a team card **Start**, TD-265, TD-563):
        read on the press, so the page opens its Start anyway / Cancel dialog when every lane is empty; with
        what no lane will take (`no_lane`, `no_lane_line`, TD-1573, built by TD-1687), read for the press alone."""
        if hosts.is_node():
            raise HTTPException(409, node_org_note())
        if await asyncio.to_thread(teamstore.first_shape_off):  # a Start sets the mark and creates no lane (§4.9d)
            return JSONResponse({"line": "", "empty": False, "roles": {}})
        org, _notes = org_here()
        got = await asyncio.to_thread(teamrun.lanes, rpc, org, name, host_name(), no_lane=True)
        return JSONResponse(got or {"line": "", "empty": False, "roles": {}})

    @app.post("/api/teams/{name}/start")
    async def api_team_start(name: str, request: Request):
        body: Any = {}
        if request.headers.get("content-type", "").startswith("application/json"):
            with contextlib.suppress(ValueError):  # a body that is not JSON reads as none, never a 500
                body = await request.json()
        body = body if isinstance(body, dict) else {}
        if hosts.is_node():
            raise HTTPException(409, node_org_note())  # the strip's note, as the toast (§4.4a)
        if await asyncio.to_thread(teamstore.first_shape_off):
            return await _team_mark(name, True, body)
        org, _notes = org_here()
        if not body.get("anyway"):
            # every lane empty is the dialog's to ask (§4.5a, TD-265); a press that reaches here
            # without **Start anyway** — the lanes emptied since — is refused, as `ao team start` is
            picks = await asyncio.to_thread(teamrun.lanes, rpc, org, name, host_name())
            if picks and picks["empty"]:
                raise HTTPException(409, f"{teamrun.NOTHING_TO_PICK} ({picks['line']})")
        try:
            _plan, result = await asyncio.to_thread(teamrun.start, rpc, org, name, host_name())
        except (teams.TeamError, ValueError, AgentError, AgentUnavailable) as e:
            # A failed pre-flight check created nothing (§4.9): the toast is the whole outcome.
            raise _team_http(e) from None
        return JSONResponse({"ok": True, **result})

    @app.post("/api/teams/{name}/flow/apply")
    async def api_team_flow_apply(name: str):
        """The team card's **Apply** beside *flow changed* (§4.5a, §4.9c *Switching*; TD-309): what
        `ao team flow <team> --apply` does — the sit-outs, the starts and the relaunches — a person's
        own, and not on a node, as Start is not. The flows are read again after it, so the next
        delta draws what it left."""
        _first_shape_gone()
        if hosts.is_node():
            raise HTTPException(409, node_org_note())
        org, _notes = org_here()
        try:
            got = await asyncio.to_thread(teamrun.apply, rpc, org, name, host_name())
        except (teams.TeamError, ValueError, OSError, AgentError, AgentUnavailable) as e:
            raise _team_http(e) from None
        with contextlib.suppress(HTTPException):  # applied either way: a failed re-read is the next page load's
            await h.flow_views(await call("list"), org)
        return JSONResponse({"ok": True, **got})

    # design §4.9 *Add or remove a member from the team card*, §4.5a *team card: Members…* and the
    # *Members dialog* (TD-163, built by TD-172): the one control that edits a definition from the
    # page — `org.yml`, as text, through the UI process, never the host agent (§4.4a: the org file
    # is the clients'). A repo-defined team is read here and edited by PR.
    @app.get("/api/teams/{name}/members")
    async def api_team_members(name: str):
        _first_shape_gone()
        if hosts.is_node():
            raise HTTPException(409, node_org_note())
        org, _notes = org_here()
        roles = [r.name for r in repoconfig.roles(repoconfig.RepoConfig(), org.roles)]
        try:
            # a member line whose lane is in no stage draws its **up to** disabled (§4.5a *Members dialog*, TD-1545)
            lanes = await asyncio.to_thread(teamrun.lane_refusals, rpc, org, name, host_name())
            v = teamrun.members_view(org, name, await call("list"), roles, lanes)
        except (teams.TeamError, ValueError) as e:
            raise _team_http(e) from None
        v["roles"] = roles
        # **Open file** beside a repo team's disabled Add member and Remove (§4.5a *Members… on a
        # repo-defined team*, TD-1165), through the person's `open_in`: None under `none`
        v["open_file"] = editor_file_link(v["source"]) if v["source"] and not v["editable"] else None
        return v

    @app.post("/api/teams/{name}/members")
    async def api_team_members_edit(name: str, request: Request):  # noqa: C901 — TD-3732
        _first_shape_gone()
        body = await request.json()
        if hosts.is_node():
            raise HTTPException(409, node_org_note())
        org, _notes = org_here()
        try:
            if body.get("action") == "size":
                # **− / +** (§4.5a *Members dialog*, §4.9 *A team's size*, TD-1165): a setting, on every
                # team a repo's included — one step from the line's size now, through `teamrun.resize`
                line, step = str(body.get("line") or ""), int(body.get("step"))
                if step not in (-1, 1):
                    raise HTTPException(400, "step is -1 or 1")
                try:
                    n = len(teams.find(org, name).line(line).names()) + step
                except ValueError as e:
                    raise teams.TeamError(str(e)) from None
                got = await asyncio.to_thread(teamrun.resize, rpc, org, name, line, n, host_name())
                return JSONResponse({"ok": True, **got})
            if body.get("action") == "max":
                # **up to** (§4.5a *Members dialog*, §4.9 *Scaling with the work*, td-max, TD-1545): a setting, on
                # every team a repo's included — `teams.<team>.max.<line>` through `teamrun.set_max`, which on a
                # live team writes the extras held or removes the highest-placed
                line, n = str(body.get("line") or ""), body.get("n")
                if isinstance(n, bool) or not isinstance(n, int):
                    raise HTTPException(400, "an up to is a whole number of sessions, 0 or more")
                got = await asyncio.to_thread(teamrun.set_max, rpc, org, name, line, n, host_name())
                return JSONResponse({"ok": True, **got})
            view_ = teamrun.members_view(org, name, await call("list"))
            if not view_["editable"] or org.path is None:
                raise teams.TeamError(f"team {name} is {view_['note'] or 'not in org.yml'}")
            if body.get("action") == "add":
                lane = [x.strip() for x in str(body.get("lane") or "").split(",") if x.strip()]
                got = await asyncio.to_thread(
                    teamrun.add_member, rpc, org.path, name, host_name(),
                    role=str(body.get("role") or ""), member=str(body.get("name") or "").strip(), lane=lane,
                )  # fmt: skip
            elif body.get("action") == "remove":
                got = await asyncio.to_thread(
                    teamrun.remove_member,
                    rpc,
                    org.path,
                    name,
                    index=int(body.get("index")),
                    role=str(body.get("role") or ""),
                    host=host_name(),
                )
            else:
                raise HTTPException(400, "action is add, remove, size or max")
        except (teams.TeamError, ValueError, TypeError, AgentError, AgentUnavailable) as e:
            raise _team_http(e) from None
        return JSONResponse({"ok": True, **got})

    @app.post("/api/teams/{name}/stop")
    async def api_team_stop(name: str, request: Request):
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        now = bool(body.get("now"))
        if hosts.is_node():
            raise HTTPException(409, node_org_note())
        if await asyncio.to_thread(teamstore.first_shape_off):
            if now:
                raise HTTPException(409, teamrun.NO_STOP_NOW)
            return await _team_mark(name, False, body)
        org, _notes = org_here()
        try:
            st = await asyncio.to_thread(teamrun.stop_members, rpc, org, name, now=now)
        except (teams.TeamError, ValueError, AgentError, AgentUnavailable) as e:
            raise _team_http(e) from None
        pending = None
        if st.lead is not None and name in stopping_leads:
            # Two presses, or a slow first stop: the lead is already being stopped and a second task
            # would send it a second wrap-up or kill, whose failure the first would swallow.
            return JSONResponse(
                {
                    "ok": True,
                    "team": name,
                    "now": now,
                    "sessions": st.acted,
                    "manager": None,
                    "text": f"{name}: already stopping — its manager follows when the members settle",
                }
            )
        if st.lead is not None:
            # §4.9's order is members, then the lead once they settle — up to the wrap-up window,
            # which is minutes. The page must not hold a request open that long, so the second half
            # runs behind the response and the state deltas on /events show it happening.
            pending = st.lead.get("name") or st.lead["id"]
            stopping_leads.add(name)
            task = asyncio.create_task(asyncio.to_thread(teamrun.stop_lead, rpc, st))
            background.add(task)
            task.add_done_callback(_lead_stopped(name, pending))
        msg = f"{name}: {stop_tail(st.acted, now)}"
        if pending:
            msg += f" — {pending} follows when they settle"
        for e in st.acted:
            if e["role"] == "person":
                msg += f"; {e['action']}"
        return JSONResponse(
            {"ok": True, "team": name, "now": now, "sessions": st.acted, "manager": pending, "text": msg}
        )


def stop_tail(acted: list[dict[str, Any]], now: bool) -> str:
    """What a Wind down's or a Stop now's toast says it did (design §4.9a *A Wind down marks its members*,
    TD-1898): *wrap-up sent to N sessions*, N the sessions the wrap-up reached (Stop now's *killed N*), then
    *, m finished and marked*, each *<name> killed (brief not in)* and *, n refused: <name> (<why>)* where there
    are any. A person's session is left alone (§4.9) and named after it by the caller."""
    rows = [e for e in acted if e["role"] != "person"]
    refused = [e for e in rows if e.get("refused")]
    marked = sum(1 for e in rows if e.get("marked"))
    brief = [e for e in rows if e.get("brief_killed")]
    if now:
        n = sum(1 for e in rows if e.get("action") == "killed")
    else:
        n = sum(1 for e in rows if e.get("action") == "wrap-up sent")
    msg = f"{'killed' if now else 'wrap-up sent to'} {n} session{'' if n == 1 else 's'}"
    if marked:
        msg += f", {marked} finished and marked"
    for e in brief:
        msg += f", {e.get('name') or e['id']} killed (brief not in)"
    if refused:
        why = ", ".join(f"{e.get('name') or e['id']} ({str(e['action']).removeprefix('refused: ')})" for e in refused)
        msg += f", {len(refused)} refused: {why}"
    return msg


def _help_routes(app: FastAPI, h: SimpleNamespace) -> None:
    """The Help page (design §4.5 screen 10, §4.5a *Help page*; TD-157, built by TD-167)."""

    @app.get("/help", response_class=HTMLResponse)
    async def help_page(request: Request):
        """Every control that has a paragraph in §4.5a *The help text*, by screen, each under a
        heading whose id is the control's, so a mark's *every control → Help* lands on its group.
        Display only — nothing on it is a control — and fixed text from `help.py`, which
        `tests/test_help.py` holds equal to the design's list."""
        screens = [(sid, title, [helpmod.BY_KEY[k] for k in keys]) for sid, title, keys in helpmod.SCREENS]
        return templates.TemplateResponse(
            request,
            "help.html",
            {
                "screens": screens,
                "host": host_name(),
                "active": "",
                "usage": await chip_usage(h.call),
                "build_chip": await chip_build(h.call),
                "volatile": hosts.local_host().volatile,
            },
        )


async def director_defined(h: Any) -> bool:
    """`org.yml` defines `director:` (§4.9b *The director seat*); an org that cannot be read defines none."""
    try:
        org = await h.defs()
    except Exception:  # noqa: BLE001 — display only: a definition that does not read draws no chip
        return False
    return getattr(org, "director", None) is not None


def director_shown(defined: bool, sections: Mapping[str, Any]) -> bool:
    """Whether the Queue's **Director** chip and the Inbox rail's **Director** line are drawn (§4.9b *The Director
    filter*, §4.5a, TD-1935): where `org.yml` defines `director:` (`defined`), while `director.work` is on or an open
    mail from the director seat stands (`inbox_sections`' `director_open`)."""
    return defined and (uiconf.director_work() or bool(sections.get("director_open")))


async def card_mail(
    h: Any,
    fleet: list[dict[str, Any]],
    index: Any,
    cards: Any = (),
    raw: bool = False,
    starts: bool = True,
    sessions: Sessions | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """What is attached to each Queue card (§4.5 screen 12 *What is attached to a card*, TD-771, TD-828): the
    Inbox's own sections over the same reads, and `attach`'s cards, each `home: queue` row in its card's section —
    with *Later*'s ledger rows and the board's lines not yet due, folded or not, whose entry a card holds. It draws no
    row (the Queue's pages attach and draw from their own read, `queue_read`): the start road and `ao card` read each
    item's id and fields. `h` is the app's namespace or a `Readings`; `raw` is `attach`'s (`ao card`'s read,
    TD-1411). `sessions` is the request's index of `fleet` where it has made one."""
    mine = await h.mine() if hasattr(h, "mine") else None
    if mine is not None:  # the person's view kept by the rows' build: read, never derived (TD-3217)
        sections, later = mine["sections"], mine["later"]
    else:
        sections, later = await mail_reading(h, fleet, index)
    mail = attach_cards(sections, later, sessions or fleet, cards, lambda e, sec: "", raw=raw, starts=starts)
    if mine is not None and mine.get("loading"):  # `_rows_loading()`'s: no row, which is not *no item* (TD-4619)
        mail["loading"] = True
    return sections, mail


def attach_cards(
    sections: Mapping[str, Any],
    later: Any,
    fleet: Fleet,
    cards: Any,
    drawn: Callable[[Any, str], Any],
    raw: bool,
    starts: bool,
    wanted: Collection[str] | None = None,
) -> dict[str, Any]:
    """`attach` over sections already derived, the cards of `cards` naming each item's *with you* and Start session;
    with `wanted`, those cards' items alone."""
    by_id = {str(c.get("id")): c for c in cards if isinstance(c, dict)}
    fleet = as_sessions(fleet)
    opened = OpenEntries(by_id.values())
    return attach(
        sections,
        drawn,
        later,
        (lambda c, item, on_row, asked: item_start(by_id[c], item, fleet, on_row, asked, opened) if c in by_id else {})
        if by_id and starts
        else None,
        (lambda c, item: _with_you(by_id.get(c), item)) if by_id else None,
        raw=raw,
        wanted=wanted,
    )


class OpenEntries:
    """The open entries of the cards, by which an item's button is **Tell me more** and not **Start session**: listed
    when the first item that asks about an entry is drawn, and not at all where none does (§4.5 *The card page's own
    time*, TD-4833)."""

    def __init__(self, cards: Iterable[Mapping[str, Any]]) -> None:
        self._cards = cards

    @cached_property
    def _ids(self) -> set[str]:
        return {q for c in self._cards if c.get("start") for q in sum(card_entries(c), [])}

    def __contains__(self, qid_: object) -> bool:
        return qid_ in self._ids


def rows_index(queue: Mapping[str, Any], got: Mapping[str, Any], step: ReadingStep | None = None) -> cardfind.Index:
    """The find's index of one kept reading (§4.4 *The find's index is made after the rows are kept*, TD-4157): its
    `queue` reading and the person's sections and *Later*, none of them written. A reading of its own
    (`reading.one_reading`): what it reads for every card is read once. `step` is the half of the view made of that
    reading at its build (`reading_step`), which this then does not make."""
    mine = got["people"][PERSON]
    with reading_mod.one_reading():
        return find_index(queue, mine["sections"], mine["later"], step)


def find_index(
    queue: Mapping[str, Any], sections: Mapping[str, Any], later: Any, step: ReadingStep | None = None
) -> cardfind.Index:
    """What the Queue's find matches against (§4.5 screen 12 *The read*, TD-3942): the Queue's view over the `queue`
    reading and the cards' mail read raw, and each card's and completed line's words by place. No Start session is
    read, and no fleet names a session: the reading alone does."""
    cards = [*(queue.get("cards") or ()), *(queue.get("completed") or ())]
    mail = attach_cards(sections, later, [], cards, lambda e, sec: "", raw=True, starts=False)
    return cardfind.index(queue_view(queue, datetime.now(UTC), mail, step=step))


async def mail_reading(
    h: Any,
    fleet: list[dict[str, Any]],
    index: Any,
    choices: list[dict[str, str]] | None = None,
    inbox: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], Any]:
    """What `card_mail` attaches, before it is drawn (§4.5 screen 12 *What is attached to a card*, TD-771, TD-828):
    the Inbox's own sections over the same reads and *Later*'s rows (`split_later`), by the cards of `index`. A
    process that keeps no rows' derivation (`inbox_reading`'s, whose part the rows' build keeps whole)."""
    part = await inbox_reading(h, fleet, index, choices, inbox)
    return part["sections"], part["later"]


async def inbox_reading(
    h: Any,
    fleet: list[dict[str, Any]],
    index: Any,
    choices: list[dict[str, str]] | None = None,
    inbox: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The Inbox's rows over one set of reads (§4.5 screen 6; §4.5 *The Inbox's own time* item 2, TD-3262): the person
    inbox as drawn (`got`), the state rows, the sections `inbox_sections` makes of them with the board horizon, the
    Queue's card index (`index`) and the archive line's count; *Later*'s rows the cards attach (`later`); and what the
    Inbox page draws beside them — the horizon after the cards took their lines (`hz`) and its note, the ledger's rows
    left to *Later* (`lf`), the rail's rows and whether `director:` is defined. The rows' build keeps it whole; a
    process that keeps none derives it, as the Inbox's routes did before."""
    choices = board_choices() if choices is None else choices
    inbox = inbox if inbox is not None else await h.person_inbox(fleet, choices=choices)
    with timing.part("states"):
        states = await h.person_states(fleet)
    hz, note = await h.board_view(choices)
    hz = with_standings(hz, fleet)
    # the ledger first: what a board line covers is read through its open entries (TD-1380)
    lf = await h.ledger_view(fleet, inbox["entries"], inbox.get("handed") or ())
    roots = await h.repo_roots()
    with timing.part("sections"):
        sections = await timing.off(
            inbox_sections,
            inbox["entries"],
            states=states,
            trail=inbox.get("trail") or (),
            attention_snoozed=inbox.get("attention_snoozed"),
            stops=inbox.get("stops"),
            handed=inbox.get("handed") or (),
            boards=hz["due"] + hz["waiting"],
            snoozed=hz["snoozed"],
            fleet=fleet,
            cards=index,
            roots=roots,
            entries_open=lf.get("entries"),
            recommended=lf.get("recommended") or (),
            archived_week=inbox.get("archived_week") or 0,
        )
    # the ledger's rows and the board's lines not yet due whose entry a Queue card holds are drawn there (§4.5 screen 6
    # *Where a row is drawn*, TD-771): *Later* keeps the rest. One split answers both: which rows a card takes does not
    # depend on the due lines (TD-3410)
    with timing.part("later"):
        lf, ahead, later, unshown = split_later(
            lf, hz["ahead"], index, hz["hidden"], hz["due"], lf.get("entries"), hz["waiting"]
        )
    hz = horizon_left(hz, ahead, unshown)
    return {
        "got": inbox,
        "states": states,
        "sections": sections,
        "later": later,
        "hz": hz,
        "board_note": note,
        "lf": lf,
        "rail": rail_rows(sections, hz["ahead"], ledger_rows(lf)),
        "director": await director_defined(h),
    }


async def kept_start(
    h: Any,
    records: list[dict[str, Any]],
    reading: Mapping[str, Any],
    card: Mapping[str, Any],
    card_id: str,
    item: str,
    repo: str,
    ref: str,
) -> tuple[str, str, list[str]]:
    """The kept path's checks on `/api/ledger/start` (§4.5 screen 12 *Three verbs: An item on a kept card*,
    TD-1618), made at the press: the card is kept — an open item that needs the person is attached to it, by the
    `queue` reading's completed cards (`reading`, their ids and `types`) and the card's mail read as the page reads
    it — `item` is one of its Decide or Do items, and `ref` is that item's `on_row`. Every failure, a mail read that
    raises among them, is the one 409 *the item is no longer open on the card around TD-n*. Answers the archived
    entry's `TD-NNN` (the card's `qid` spelling), its type from the card's `types` (the first entry type where
    `types` lacks it), and *waits on me*: every Decide and Do item of the card by its id."""
    nope = HTTPException(409, f"the item is no longer open on the card around {card_id} — nothing was started")
    if not card or not item:
        raise nope
    try:
        got = (await card_mail(h, records, card_index(reading)))[1]
    except Exception as e:  # a kept press never starts unchecked
        raise nope from e
    wants = card_wants((got.get("cards") or {}).get(card_id), "", False)
    items = [m for w in WANTS for m in wants.get(w) or () if not (m.get("red") or m.get("fork") or m.get("holder"))]
    pressed = next((m for m in items if str(m.get("item") or "") == item), None)

    def norm(q: Any) -> str:  # a `qid`, however the card spells it: `TD-3` and `TD-003` are one entry
        name, _, tid = str(q or "").partition("#")
        return qid(name, tid) if ITEM_REF.fullmatch(tid) else str(q or "")

    here = qid(repo, ref) if ITEM_REF.fullmatch(ref) else ""
    if (
        not here
        or pressed is None
        or norm(pressed.get("on_row")) != here
        or here not in map(norm, card.get("ids") or ())
    ):
        raise nope
    types = {norm(k): v for k, v in (card.get("types") or {}).items()}
    type_ = str(types.get(here) or "")
    type_ = type_ if type_ in orgmod.ENTRY_TYPES else orgmod.ENTRY_TYPES[0]
    return here.partition("#")[2], type_, waits_on_me([], wants)


async def steps_start(
    h: Any,
    records: list[dict[str, Any]],
    reading: Mapping[str, Any],
    pairs: Sequence[tuple[str, str]],
    repo: str,
    entries: Sequence[Any] = (),
) -> tuple[str, str, list[str], list[str]]:
    """The grouped steps' checks on `/api/ledger/start` (§4.5 screen 12 *The grouped steps*, TD-3497): each `(card,
    item)` checked as a kept card's item is — the card kept, or open (a moved repo's step, TD-4092, its type from
    `entries`, the repo's ledger reading), the item one of its Decide or Do items and its `on_row` an entry of that
    card in `repo` — each on its own, one that fails dropped, and a press left with none refused. Answers
    the first survivor's `TD-NNN` and type, the surviving items in the order given, and the listed entries' `qid`s,
    the first survivor's first."""
    nope = HTTPException(409, "none of the listed steps is still open — nothing was started")
    try:
        got = (await card_mail(h, records, card_index(reading)))[1]
    except Exception as e:  # never started unchecked
        raise nope from e
    completed = {str(c.get("id")): c for c in reading.get("completed") or [] if isinstance(c, dict)}
    for c in reading.get("cards") or []:
        if isinstance(c, dict):
            ids = sum(card_entries(c), [])
            types = {q: e.get("type") for q in ids for e in entries if same_td(e.get("id"), q.partition("#")[2])}
            completed.setdefault(str(c.get("id")), {"ids": ids, "types": types})

    def norm(q: Any) -> str:
        name, _, tid = str(q or "").partition("#")
        return qid(name, tid) if ITEM_REF.fullmatch(tid) else str(q or "")

    found: list[tuple[str, str, str]] = []  # (qid, type, item)
    for card_id, item in pairs:
        card = completed.get(card_id)
        if not card or not item or any(f[2] == item for f in found):
            continue
        wants = card_wants((got.get("cards") or {}).get(card_id), "", False)
        m = next((m for w in WANTS for m in wants.get(w) or () if str(m.get("item") or "") == item), None)
        here = norm((m or {}).get("on_row"))
        if m is None or here.partition("#")[0] != repo or here not in map(norm, card.get("ids") or ()):
            continue
        types = {norm(k): v for k, v in (card.get("types") or {}).items()}
        type_ = str(types.get(here) or "")
        found.append((here, type_ if type_ in orgmod.ENTRY_TYPES else orgmod.ENTRY_TYPES[0], item))
    if not found:
        raise nope
    first, type_, _ = found[0]
    return first.partition("#")[2], type_, [f[2] for f in found], list(dict.fromkeys(f[0] for f in found))


def card_questions(wants: Mapping[str, Any]) -> list[tuple[str, tuple[str, str, str]]]:
    """`(item id, question)` for each item of a card's `wants` that asks one (`queue.question_of`, TD-4169): its
    Decide items, and the grey ones asked early."""
    return [
        (str(m.get("item") or ""), m["question"])
        for w in ("decide", "answered")
        for m in wants.get(w) or ()
        if m.get("question")
    ]


def entry_asks(entry: Mapping[str, Any] | None) -> bool:
    """Whether a ledger entry asks the person a question now (§4.9i, TD-4169): their decision gate, not put off, and
    no step of theirs."""
    if entry is None or ledger_mod.person_need(entry) != "decision":
        return False
    return bool(entry.get("moved")) or not ledger_mod.is_person_owner(entry.get("owner"))


def _with_you(card: Any, item: str) -> str | None:
    """The person's own session holding a card's entry `item` (`<repo>#TD-n`), by name, where the card's reading
    says one does (its row's `with_you`, §4.4 *A row's state*, TD-1281); else None."""
    rows = [card.get("top"), *(card.get("rows") or [])] if isinstance(card, dict) else []
    return next(
        (r["with_you"] for r in rows if isinstance(r, dict) and r.get("qid") == item and r.get("with_you")), None
    )


def _settings_routes(app: FastAPI, h: SimpleNamespace) -> None:  # noqa: C901 — whole: it only registers this page's routes, and each of them is counted by itself
    """The Settings page (design §4.5 screen 8, §4.5a *Settings page*; TD-148): the page and its
    writes. Every write goes through the host agent's `set_settings` — a person's own, refused to a
    session — and every read of `settings.yml` through its `settings` read; this process reads only
    the files the clients read (`profiles.yml`, `hosts.yml`, the org, each repo's `.shiftlead.yml`)."""
    call = h.call

    @app.get("/api/queue/card")
    async def queue_card(id: str = "") -> JSONResponse:
        """One Queue card whole for `ao card` under a pane or with `--ui` (§4.7 *`ao card`*, TD-1411): `Readings.card`
        with no mail's words — each mail item its id, kind, sender and time. 200 with the card, `completed` or
        `ambiguous`; 404 where no open card holds `id`; 503 with the host agent down; 502 from a home that serves no
        Queue; 400 for any other refused read."""
        try:
            got = await h.card(id, words=False)
        except CardRefused as e:
            if e.kind == "down":
                return JSONResponse({"agent_down": True}, status_code=503)
            if e.kind == "no_queue":
                return JSONResponse({"error": f"the home did not serve the Queue: {e.why}"}, status_code=502)
            return JSONResponse({"error": e.why}, status_code=400)
        if got is None:
            return JSONResponse({"error": f"no open card holds {id}"}, status_code=404)
        return JSONResponse(json.loads(json.dumps(got, default=str)))  # rows carry dates

    async def queue_read(request: Request, *also: str) -> SimpleNamespace:  # noqa: C901 — TD-3732
        """The reads a Queue or card page draws from (§4.5 screen 12; TD-771, TD-1762), the two pages' one road.

        The cards and what is attached to them are the **kept pair** (§4.5 *The Queue's own time* item 2, TD-4704):
        the rows' keeper's `queue` reading with the person's sections and *Later*, with no `queue` RPC, no wait for a
        build and no copy. Where the pair does not stand the cards come from the `queue` RPC and are drawn with the
        rows kept, taken before the RPC is asked, with no second wait. Where no rows are kept, or the pair has no
        `queue` reading, the whole road is the RPC and then the rows at or past it. `rev` is that of the rows drawn,
        None where none are kept. The other reads are `whoami`, `list`, `host`, and for a page `usage`, `gate` and
        `also`: where the pair stands each is the keeper's (`RowsKeeper.answers`, item 6, TD-4893), and those it does
        not hold, every one where the pair does not stand, are asked at once; each comes back as its answer or the
        failure it met. `choices`, the boards a row may be put on, are the kept rows' where rows are drawn from them
        (*The card page's own time*, TD-4819), None where this read came by none."""
        repos_omit(REPOS_OMIT_INBOX)
        with timing.step("rows"):
            pair = await h.pair()
        mine = None if pair is None else (pair.got.get("people") or {}).get(PERSON)
        rev = None if h.rows.peek() is None else h.rows.rev
        agent_down, got, why = False, None, ""
        step = None  # the view's half that was made with the kept reading, where that reading is drawn (TD-4824)
        kept_reads: dict[str, Any] = {}  # shared with the keeper and every load: never written
        if mine is not None and pair.queue is not None and pair.stands:
            got, step = pair.queue, pair.step
            kept_reads = h.rows.answers()  # in one step with the pair
        else:
            try:
                got = await call("queue")
            except HTTPException as e:
                if e.status_code == 503:
                    agent_down = True
                else:
                    why = f"the home did not serve the Queue: {e.detail}"  # an older home: no `queue` RPC
            if mine is None:
                wait_for_queue(got)  # the cards' mail is read at or past the cards (TD-3217)
        asks = ["list", "host", *([] if request.query_params.get("part") else ["usage", "gate", *also])]
        missing = [m for m in asks if m not in kept_reads]
        # `whoami` beside them (`_ASKS_WHOAMI`), every answer waited for, so the banner is this load's (TD-4833);
        # `read_who` raises nothing and keeps the last note where its read failed
        who = []
        if "whoami" in kept_reads:
            h.say_who(request, kept_reads["whoami"])
        else:
            who = [h.read_who(request)]
        answers = await asyncio.gather(*who, *(call(m) for m in missing), return_exceptions=True)
        said = {m: kept_reads[m] for m in asks if m in kept_reads}
        said.update(zip(missing, answers[len(who) :], strict=True))
        fleet, listed = said["list"], True
        if isinstance(fleet, BaseException):
            if not isinstance(fleet, HTTPException):
                raise fleet
            if fleet.status_code == 503 and got is not None:  # gone since the cards were kept
                agent_down, got = True, None
            fleet, listed = [], False
        # the promote reading, read once: the completed lines' live mark (TD-904) and the top bar's build chip
        info: dict[str, Any] | None = None
        with contextlib.suppress(Exception):  # display only, as the chip is: no mark, never a failed page
            if not agent_down and not isinstance(said["host"], BaseException):
                info = dict(said["host"])
        sections, later, loading, defined, choices = None, None, False, False, None
        # the rows are the Inbox's, not the Queue reading's: *Alerts*, *Also for you* and the promote lines are drawn
        # while the Queue is not served too (§4.5d *Drawn whatever else fails*), and with the host agent down the kept
        # rows stand, as the Inbox's do
        if listed or mine is not None:
            cards_of = got or {}
            if mine is not None:
                held = pair.held  # the rows a press holds out, dropped into new lists: the kept ones are shared
                sections = sections_held(mine["sections"], held, datetime.now(UTC)) if held else mine["sections"]
                later = mine["later"]
                choices = pair.got.get("choices")  # the build's, shared and only read
            else:
                with contextlib.suppress(HTTPException), timing.step("rows"):
                    kept = await h.mine()
                    if kept is not None:
                        sections, later, loading = kept["sections"], kept["later"], bool(kept.get("loading"))
                        choices = kept.get("choices")  # None while the rows are still loading
                    else:  # no keeper: derived, as before it
                        # once for the request, the drawing and the page's dialog taking these; off the loop
                        choices = await asyncio.to_thread(board_choices)
                        sections, later = await mail_reading(h, fleet, card_index(cards_of), choices)
        if sections is not None:
            defined = await director_defined(h)  # the Director chip (§4.9b *The Director filter*, TD-1935)
        teams: dict[str, str] = {}
        with contextlib.suppress(Exception):
            teams = {n: t.repo for n, t in (await h.defs()).teams.items() if t.repo}
        # every switched team, a file defining it or not, on its setting's repo: its chip (§4.9d, TD-2584)
        teams.update(uiconf.switched_teams())
        return SimpleNamespace(
            agent_down=agent_down,
            loading=loading,
            got=got,
            step=step,
            why=why,
            fleet=fleet,
            said=said,
            sections=sections,
            later=later,
            rev=rev,
            teams=teams,
            info=info,
            defined=defined,
            choices=choices,
        )

    def queue_attached(request: Request, rd: SimpleNamespace, wanted: Collection[str] | None = None) -> SimpleNamespace:
        """What is attached to each card (§4.5 screen 12, TD-771, TD-828) from `queue_read`'s rows, each row drawn by
        the Inbox's own renderer when its card is (`queue_view`'s second step), with the sessions' index, the top
        bar's numbers, whether the **Director** chip is drawn and the boards it drew with (`choices`, the kept rows' or,
        where there are none, read here; None with no rows to draw). It reads the kept rows and writes none of them.
        With `wanted`, those cards' rows alone are attached (TD-4833); `attach(ids)` attaches other cards' besides."""
        none = SimpleNamespace(
            need_row=None,
            mail={},
            attach=lambda ids: {},
            sessions=None,
            tabs={},
            director=False,
            choices=rd.choices,
        )
        if rd.sections is None:
            return none
        # once for the request, never once a row (§4.5 *Page loads*, TD-879)
        choices = rd.choices if rd.choices is not None else board_choices()
        one = templates.get_template("queue_mail.html")
        origin = page_origin(request)
        whole = request.url.path.startswith("/card/")  # a card's own page reads each *context* whole
        sessions = as_sessions(rd.fleet)

        def row(e: Mapping[str, Any], sec: str) -> Markup:
            # the card's own repo, which *The Queue's words* bare ids by (§4.5 screen 12, TD-1809)
            own = own_repo(e.get("on_card"))
            return Markup(
                one.render(e=e, section=sec, origin=origin, board_choices=choices, own=own, whole_folds=whole)
            )

        # a kept card's items start sessions too (TD-1618): its id must be in `attach_cards`' cards
        cards = [*((rd.got or {}).get("cards") or ()), *((rd.got or {}).get("completed") or ())]

        def need_row(e: Mapping[str, Any], sec: str) -> Markup:
            # a row of *Alerts* or *Also for you* (§4.5d): the card renderer, with Snooze, Details, its folds whole
            return Markup(
                one.render(
                    e=e, section=sec, origin=origin, board_choices=choices, own="", whole_folds=True, in_need=True
                )
            )

        def attached(ids: Collection[str] | None) -> dict[str, Any]:
            mail = attach_cards(rd.sections, rd.later, sessions, cards, row, raw=False, starts=True, wanted=ids)
            if rd.loading:  # `_rows_loading()`'s: no row, which is not *no item* (TD-4619)
                mail["loading"] = True
            return mail

        director = director_shown(rd.defined, rd.sections)
        return SimpleNamespace(
            need_row=need_row,
            mail=attached(wanted),
            attach=attached,
            sessions=sessions,
            tabs=tab_counts(rd.sections),
            director=director,
            choices=choices,
        )

    async def queue_chips(rd: SimpleNamespace) -> dict[str, Any]:
        """A full Queue or card page's usage and build chips (§4.5 *Top bar*), the step `chips`, made while its view is
        on a worker thread (*The card page's own time*, TD-4786). A chip that fails is no chip."""
        usage, gate = rd.said.get("usage"), rd.said.get("gate")

        async def used() -> dict[str, Any]:
            if rd.agent_down or isinstance(usage, BaseException):
                return {}
            return await chip_usage(call, rd.fleet, usage, {} if isinstance(gate, BaseException) else gate)

        async def built() -> dict[str, str] | None:
            return None if rd.agent_down or rd.info is None else await chip_build(call, rd.info)

        with timing.step("chips"):
            chip, build_chip_ = await asyncio.gather(used(), built())
        return {"usage": chip, "build_chip": build_chip_}

    async def draw_page(request: Request, rd: SimpleNamespace, draw: Callable[[], SimpleNamespace]) -> SimpleNamespace:
        """`draw` run off the loop, so a press or another page is answered meanwhile (§4.5 *The Queue's own time*
        item 2); for a whole page the chips are made beside it (`drawn.chips`, {} for a part)."""
        if request.query_params.get("part"):
            drawn, chips = await asyncio.to_thread(draw), {}
        else:
            drawn, chips = await asyncio.gather(asyncio.to_thread(draw), queue_chips(rd))
        drawn.chips = chips
        return drawn

    def page_chrome(tabs: Mapping[str, int], active: str) -> dict[str, Any]:
        """A full Queue or card page's top bar (§4.5 *Top bar*) beside its chips: the host and the numbers."""
        return {**tabs, "host": host_name(), "active": active, "volatile": hosts.local_host().volatile}

    def part_draw(request: Request, part_name: str, ctx: dict[str, Any]) -> tuple[Any, str]:
        """A part rendered once, and its validator, the digest of it (`part_etag`; §4.5 *Responsiveness* rule 4,
        TD-3481)."""
        answer = templates.TemplateResponse(request, part_name, ctx)
        with timing.step("render"):  # the digest's pass over the whole part is no wait in no named step (TD-3481)
            return answer, part_etag(answer.body)

    async def part_page(
        request: Request,
        rd: SimpleNamespace,
        drawn: SimpleNamespace,
        page_name: str,
        **more: Any,
    ) -> Response:
        """A Queue or card page's answer from its drawn part. `part=1` is the part alone, `304` with no body where
        the request's `If-None-Match` is its digest; the full page draws the same render inside it, carries the digest
        as `data-etag` and the drawn rows' `rev` as `data-rev`, never in the part (§4.5 *The Queue's own time*). No
        `Cache-Control`: a `no-store` answer to a script's request keeps a page out of the browser's back-forward
        cache."""
        if request.query_params.get("part"):
            if request.headers.get("if-none-match") == drawn.tag:
                return Response(status_code=304, headers={"ETag": drawn.tag})
            drawn.answer.headers["ETag"] = drawn.tag
            return drawn.answer
        page = {**drawn.ctx, **page_chrome(drawn.tabs, "Queue"), **drawn.chips, **more}
        body = drawn.answer.body.decode()
        # the sections stand above *Entries to review*, which the lists' re-read leaves alone (§4.5d)
        head, mark, tail = body.partition(needs_mod.PART_END)
        page["needs_html"] = Markup(head if mark else "")
        page["part_html"] = Markup(tail if mark else body)
        page["part_etag"] = drawn.tag
        page["rows_rev"] = rd.rev
        return templates.TemplateResponse(request, page_name, page)

    @app.get("/api/queue/find")
    async def queue_find(q: str = "") -> JSONResponse:
        """§4.5 screen 12 *The find reads the card's page too* (TD-3760): the cards and completed lines whose page
        holds every word of `q`, each with where it says it matched, naming only what ids and titles do not pass. It
        only matches, on a worker thread, against the index of the rows' build's readings, made by the first ask of them
        (*The read*, TD-3942, TD-4157); where the process keeps no rows it derives the same from the `queue` reading.
        503 with the host agent down or the rows not yet read, 502 from a home that serves no Queue."""
        steps, t0 = timing.begin(), time.perf_counter()
        words = " ".join(q.split())
        if (down := h.rows_down()) is not None:
            return JSONResponse({"error": f"host agent unreachable since {down}"}, status_code=503)
        kept, loading = await h.found()
        if loading:
            return JSONResponse({"error": ROWS_LOADING_NOTE}, status_code=503)
        if kept is None and not words:  # the box's focus, with no index to make: nothing is derived for it (TD-4157)
            return JSONResponse({"q": words, "cards": {}, "lines": {}})
        if kept is None:
            try:
                got = await call("queue")
            except HTTPException as e:
                return JSONResponse({"error": str(e.detail)}, status_code=503 if e.status_code == 503 else 502)
            wait_for_queue(got)
            repos_omit(REPOS_OMIT_INBOX)
            fleet = await call("list")
            with timing.step("mail"):
                mine = await h.mine()
                if mine is not None:  # the kept sections, a reading with no `queue` in its build
                    sections, later = mine["sections"], mine["later"]
                else:
                    sections, later = await mail_reading(h, fleet, card_index(got))
            with timing.step("views"):
                kept = find_index(got, sections, later)
        with timing.step("find"):
            answer = await asyncio.to_thread(cardfind.match, kept, words)
        response = JSONResponse(answer)
        response.headers["Server-Timing"] = timing.finish(steps, "queue_find", (time.perf_counter() - t0) * 1000)
        return response

    @app.get("/queue", response_class=HTMLResponse)
    async def queue_page(request: Request):
        """design §4.5 screen 12 / §4.5a **Queue page** (TD-748, built by TD-771): one card per effort,
        ranked by the person, in three groups — Recently completed with its window picker, In progress
        with the other work, Up next numbered with the grip and ⤒ ↑ ↓ — from the home's `queue`
        reading (`ui.queue.queue_view`). `part=1` is the lists alone, which the page re-reads on its
        poll and on the `queue` event. `?card=…`, every item address written before TD-1558, redirects to that
        card's page with its `row=` and `item=` (§4.5 screen 12 *Addresses*, TD-1762)."""
        qp = request.query_params
        if qp.get("card") and not qp.get("part"):
            keep = urlencode([(k, qp[k]) for k in ("row", "item") if qp.get(k)])
            return RedirectResponse(f"/card/{quote(qp['card'], safe='')}{'?' + keep if keep else ''}", status_code=303)
        rd = await queue_read(request, "intake")
        # `?row=<key>` (§4.5d *The links move with the rows*): a row now on a card opens that card's page, one that
        # has ended says so above the sections; the rest the page's script brings into view
        gone, key = False, needs_mod.row_key(qp.get("row") or "")
        if key and not qp.get("part") and rd.sections is not None and not rd.loading:
            where, e = needs_mod.landing(rd.sections, key)
            if where == "card" and e is not None:
                return RedirectResponse(notify.queue_path(str(e["on_card"]), None, str(e["id"])), status_code=303)
            if where == "notes":
                return RedirectResponse(f"/notes?row={quote(key, safe='')}", status_code=303)
            gone = where == "gone"
        drawn = await draw_page(request, rd, partial(queue_draw, request, rd))
        return await part_page(request, rd, drawn, "queue.html", row_gone=gone, **drawn.more)

    card_markup = cardkeep.Store()  # the sent cards' markup, beside the kept rows and shared by every load

    def queue_draw(request: Request, rd: SimpleNamespace) -> SimpleNamespace:
        """The Queue's view, its attached rows, the part and its digest, and *Entries to review* with them for a
        whole page: one call on a worker thread."""
        # the filter row (§4.5 screen 12 *Filters*, §4.5a *Queue page: filters, find*): carried in the URL,
        # what it hides marked, never dropped — a move's neighbours are the whole Up next order
        picks = queue_picks(request.query_params)
        promotes = (rd.info or {}).get("promotes")
        # Recently completed sends the picked window's lines alone (§4.5 *Page loads*, TD-882)
        part = bool(request.query_params.get("part"))
        opened = str(request.query_params.get("open") or "").split(",")
        # the view in three steps (§4.5 screen 12 *The Queue's own time* items 1 and 5): the mail attached to the
        # cards (`attach`), every card as far as the counts, the picks and a stub read with the cut and the stubs
        # (`view`), then the sent cards gathered, looked up among the kept markup and drawn where not there, and the
        # sent lines' second step (`cards`)
        with timing.step("attach"):
            at = queue_attached(request, rd)
        window = queue_window(request.query_params)
        with timing.step("view"):
            view = send_window(
                apply_picks(  # a moved repo's steps in their box first (TD-4092)
                    gather_steps(
                        queue_view(
                            rd.got,
                            datetime.now(UTC),
                            at.mail,
                            promotes,
                            at.sessions or rd.fleet,
                            draw=False,
                            step=rd.step,
                            window=window,
                        )
                    ),
                    picks,
                    rd.teams,
                ),
                window,
            )
            # Up next's first thirty, Waiting's first ten and the window's newest thirty completed lines, a stub for
            # each of the rest, every count whole (§4.5 screen 12 *Up next*, *Waiting* and *Recently completed*: *Only
            # what is shown*, TD-3246, TD-3330, TD-3331): the page cut or whole as one — whole on `open=up_next`, on a
            # load with a find, and on a load of 35 Up next cards or fewer beside 15 Waiting or fewer and 35 day
            # lines or fewer
            view = bound_queue(
                view, picks, rd.teams, whole="up_next" in opened or (not part and bool(picks["find"])), load=not part
            )
        with timing.step("needs"):
            needs_part = needs_draw(rd, at, view, picks)
        with timing.step("cards"):
            # the settings' count the keeper holds: a write moves what a row draws (TD-4820)
            drawn_with = cardkeep.shared(page_origin(request), at.choices, h.rows.settings)
            cardkeep.draw_sent(view, cardkeep.Load(card_markup, drawn_with))
        ctx = {
            "q": view,
            "needs": needs_part,
            "picks": picks,
            "pq": picks_query,
            "chips": filter_chips(rd.teams, view["repos"], picks["team"], at.director),
            "team_repos": rd.teams,  # a team chip's repo, which the browser's apply reads as the server's does (TD-829)
            "labels": WINDOW_LABEL,
            "words": WINDOW_WORD,
            "why": rd.why,
            "agent_down": rd.agent_down,
            "rows_loading": rd.loading,  # before the first build: still loading (TD-3217)
        }
        answer, tag = part_draw(request, "queue_part.html", ctx)
        more: dict[str, Any] = {}
        if not part:
            got, why = rd.said["intake"], ""
            if isinstance(got, BaseException):
                if not isinstance(got, HTTPException):
                    raise got
                got, why = None, "" if got.status_code == 503 else str(got.detail)
            review, review_tag = review_draw(request, got, why, rd.got)
            more = {"review_html": Markup(review.body.decode()), "review_etag": review_tag}
        return SimpleNamespace(answer=answer, tag=tag, ctx=ctx, tabs=at.tabs, more=more)

    def needs_draw(rd: SimpleNamespace, at: SimpleNamespace, view: dict[str, Any], picks: Mapping[str, Any]) -> Any:
        """*Alerts* and *Also for you* (§4.5d, TD-3902) from the Inbox's rows, with the promote lines put on `view`.
        No chip applies while the Queue is not served."""
        sections = rd.sections or {}
        now = datetime.now(UTC)
        lines = needs_mod.promote_lines(sections)
        rows = needs_mod.card_rows(sections)
        cards: list[dict[str, Any]] = []
        for section, e in [*rows[needs_mod.ALERTS], *rows[needs_mod.ALSO], *rows["snoozed"]]:
            card = needs_mod.record(section, e, now, find=row_find(e, section), repo=row_repo(e), teams=rd.teams)
            card["html"] = at.need_row(card["e"], section) if at.need_row else ""
            cards.append(card)
        served = bool(view.get("served")) and not rd.agent_down
        got = needs_mod.pick(
            cards, lines, picks if served else {**picks, "team": [], "find": "", "filter": ""}, rd.teams
        )
        view["promote"] = lines

        def part(home: str, hidden: int = 0) -> dict[str, Any]:
            mine = [c for c in cards if c["home"] == home]
            snoozed = [c for c in mine if c["snoozed_until"]]
            return {
                "cards": [c for c in mine if not c["snoozed_until"]],
                "snoozed": snoozed,
                "back": needs_mod.back_words(snoozed) if snoozed else "",
                "more": got["more"] if home == needs_mod.ALSO else 0,
                "hidden": hidden,
                "all": picks_query(picks, team=[]),
            }

        alerts, also = part(needs_mod.ALERTS), part(needs_mod.ALSO, got["hidden"])
        drawn = bool(cards)
        return {
            "alerts": alerts,
            "also": also,
            "empty_note": drawn and (not view.get("served") or not (view.get("n") or {}).get("cards")),
        }

    def review_draw(request: Request, got: Any, why: str, queue: Any) -> tuple[Any, str]:
        """*Entries to review* drawn from the home's `intake` reading (§4.9f, TD-3639), and its digest; `why` is why
        it could not be read, said in the section's place. `queue` is the reading the titles its parts ask about are
        looked for in. The making, the template and the digest are the step `review` (TD-4892)."""
        with timing.step("review"):
            view = None
            if got:
                titles = entries_review.titles(queue, entries_review.asked(got))
                view = entries_review.view(got, datetime.now(UTC), titles)
            ctx = {"r": view, "why": why, "earlier": bool(request.query_params.get("earlier"))}
            answer = templates.TemplateResponse(request, "queue_review.html", ctx)
            return answer, part_etag(answer.body)

    @app.get("/queue/review")  # a part of the Queue and no page: its refusal is JSON
    async def queue_review(request: Request):
        """*Entries to review* alone (§4.9f, TD-3639), which the Queue re-reads on the `intake` event and its poll,
        its digest as `ETag`; `304` where the request's `If-None-Match` is that digest. A home that cannot be read is
        the home's status, so the page changes nothing it has drawn. The titles come from the kept pair's `queue`
        reading where the pair stands; the home is asked for `queue` only where it does not and a part asks
        (§4.5 *The Queue's own time* item 6, TD-4892)."""
        got = await call("intake")
        queue = None
        if got and entries_review.asked(got):
            pair = await h.pair()
            if pair is not None and pair.stands and pair.queue is not None:
                queue = pair.queue
            else:
                with contextlib.suppress(HTTPException):  # its titles alone: the section draws without
                    queue = await call("queue", omit=["completed.entries"])
        answer, tag = review_draw(request, got, "", queue)
        if request.headers.get("if-none-match") == tag:
            return Response(status_code=304, headers={"ETag": tag})
        answer.headers["ETag"] = tag
        return answer

    @app.post("/api/intake/act")
    async def api_intake_act(request: Request):
        """§4.5a *Queue page, Entries to review* (§4.9f *What each press does*; TD-3639): one press on one part, to
        `intake_act`, an operation where the page names one."""
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        if not isinstance(body, dict) or not body.get("part") or not body.get("act"):
            raise HTTPException(400, "send {part, act}")
        _log_sends(body)
        keys = ("part", "act", "choice", "pick", "words", "place", "owner", "priority")
        got = await call("intake_act", **{k: body[k] for k in keys if k in body}, **_press_args(body))
        return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})

    @app.post("/api/intake/approve")
    async def api_intake_approve(request: Request):
        """§4.9f **Approve all**: the parts drawn when it was pressed, and no later one (TD-3639)."""
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        parts = body.get("parts") if isinstance(body, dict) else None
        if not isinstance(parts, list) or not parts:
            raise HTTPException(400, "send {parts}")
        got = await call("intake_approve", parts=[str(p) for p in parts], **_press_args(body))
        return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})

    @app.get("/card/{cid:path}", response_class=HTMLResponse)
    async def card_page(request: Request, cid: str):
        """design §4.5 screen 12 *The card's page*, §4.5a *Card page* (TD-1558, built by TD-1762): one Queue card,
        drawn by the Queue's card renderer with every control and its folds open, under its line — *‹ Queue · <group>
        · <place> · <repo> · <team>* — and its bar. The card is the one whose own id equals `cid` (decoded:
        `shiftlead%23TD-1551`, `loose%3Aother%23TD-009`; `card_page_find`), from the Queue's own view over the
        home's reading; a completed card with no item for the person is its *Recently completed* line opened.
        `part=1` is the card alone, which the page re-reads; where the view holds no card with the id, the part
        carries where the page opens at load (`data-goto`: the card drawing `item=` or `row=`, else the Queue's find
        for the id)."""
        rd = await queue_read(request)
        drawn = await draw_page(request, rd, partial(card_draw, request, cid, rd))
        more: dict[str, Any] = {}
        if not request.query_params.get("part"):
            # **Put on the board**'s boards: those the view drew with, else (no rows, the home down) read for the dialog
            more["board_choices"] = (
                drawn.choices if drawn.choices is not None else await asyncio.to_thread(board_choices)
            )
        return await part_page(request, rd, drawn, "card_page.html", **more)

    def card_draw(request: Request, cid: str, rd: SimpleNamespace) -> SimpleNamespace:
        """A card page's card of the Queue's view, the part and its digest: one call on a worker thread. The one card
        asked for has its rows attached and is shaped (§4.5 *The card page's own time*, TD-4786, TD-4833)."""
        with timing.step("view"):  # the Queue's view, the card found in it and where it went (TD-3250)
            sections, later = rd.sections or {}, rd.later or ()
            # the cards the page's id can name, found before a row is attached (TD-4833)
            wanted = card_page_ids(rd.got, row_cards(sections, later), cid)
            at = queue_attached(request, rd, wanted)
            promotes = (rd.info or {}).get("promotes")
            now_ = datetime.now(UTC)

            def view_of(ids: Collection[str]) -> dict[str, Any]:
                fleet = at.sessions or rd.fleet
                mail = at.mail if ids == wanted else at.attach(ids)
                return queue_view(rd.got, now_, mail, promotes, fleet, only=ids, draw=False)

            view = view_of(wanted)
            found = card_page_find(view, cid) if rd.got is not None else None
            if found:  # the found card, or line, alone takes the second step (TD-4703)
                draw_card(found.get("card") or found["line"])
            qp = request.query_params
            goto = ""
            elsewhere = CardPageElsewhere(rd.got, sections, later, view_of)
            if rd.got is not None and found is None:
                to = elsewhere.goto(qp.get("row") or "", qp.get("item") or "")
                keep = urlencode([(k, qp[k]) for k in ("row", "item") if qp.get(k)])
                goto = f"/card/{quote(to, safe='')}?{keep}" if to and to != cid else f"/queue#{quote(cid, safe='')}"
            c = (found or {}).get("card")
            # the units the page drew that another card draws now (`u=`, the re-read's own keys): *gone — now on <card>*
            units = qp.getlist("u")[:400]
            now = elsewhere.now(c, str((c or {}).get("id") or cid), units) if units and rd.got is not None else {}
        # the page's top entry among the reading's completed ids, which the bar reads *done* by once the view holds
        # no card with the page's id (§4.5 screen 12 *The card's page*)
        top = "" if cid.startswith("loose:") else (_refs_of(cid) or [cid])[0]
        top_done = (
            found is None
            and bool(top)
            and any(
                top
                in {
                    (_refs_of(i) or [i])[0]
                    for i in [str(x.get("id") or ""), *(str(e.get("qid") or "") for e in x.get("entries") or ())]
                }
                for x in (rd.got or {}).get("completed") or ()
                if isinstance(x, dict)
            )
        )
        repo = str(((c or {}).get("top") or {}).get("repo") or "") or str(cid).removeprefix("loose:").partition("#")[0]
        team = next((n for n, r in sorted(rd.teams.items()) if r == repo), "")
        ctx = {
            "cid": cid,
            "found": found,
            "c": c,
            "synopses": cardpage.synopses(c),
            "line": (found or {}).get("line"),
            "group": (found or {}).get("group") or "",
            "group_word": GROUP_WORD.get((found or {}).get("group") or "", ""),
            "repo": repo,
            "team": team,
            "goto": goto,
            "now": now,
            "top": top,
            "top_done": top_done,
            "served": bool(view.get("served")),
            "one_repo": bool(view.get("one_repo", True)),
            "why": rd.why,
            "agent_down": rd.agent_down,
            "rows_loading": rd.loading,  # before the first build: still loading (TD-3217)
        }
        answer, tag = part_draw(request, "card_part.html", ctx)
        return SimpleNamespace(answer=answer, tag=tag, ctx=ctx, tabs=at.tabs, choices=at.choices)

    async def spend_reading(picks: dict[str, Any]) -> dict[str, Any]:
        """`seats` over the page's window, period and team (§4.4 *Spend per seat*, TD-859)."""
        args = {"window": picks["window"], **({"at": picks["at"]} if picks["at"] else {})}
        return await call("seats", **args, **({"team": picks["team"]} if picks["team"] else {}))

    @app.get("/api/spend")
    async def spend_api(request: Request):
        """The `seats` reading the Spend page draws, its `window`, `at` and `team` from the query
        (§4.5a *Spend page: Day · Week · Month, the team chips, ‹ ›*); with `record`, **one record's
        reading**, the Focus's ending card's (§4.4 *One record's reading*, §4.5a *Focus: ending card*,
        TD-1406), every other pick refused beside it as the home refuses it."""
        q = request.query_params
        if q.get("record"):
            given = {k: q[k] for k in ("window", "at", "team", "by") if q.get(k)}
            return await call("seats", record=q["record"], **given)
        return await spend_reading(spend_picks(q))

    @app.get("/api/shape")
    async def shape_api(team: str, window: str = "day"):
        """A team's `shape` reading, which the Spend page's Shape view draws (§4.5a *Spend page: Spend ·
        Shape*, TD-835)."""
        return await call("shape", team=team, window=window)

    async def shape_page(request: Request, picks: dict[str, Any]):
        """The Spend page's Shape view (§4.5 screen 13 *Shape*, TD-835): the `shape` reading of the picked
        team, or of each team on All — the teams the seat ledger read in the window and the teams with a
        record — over the current day or week."""
        from sessionorc.shape import SHAPE_MIN_HOURS

        agent_down, why, readings, teams, failed = False, "", [], set(), []
        try:
            with contextlib.suppress(HTTPException):  # an older home with no seat ledger still has its records
                for t in (await spend_reading({**picks, "team": ""})).get("teams") or []:
                    teams.add(str(t.get("team")))
            teams |= {str(r["team"]) for r in await call("list") if r.get("team")}
            teams -= {SPEND_INTERACTIVE, SPEND_OUTSIDE}
            for t in [picks["team"]] if picks["team"] else sorted(teams):
                try:
                    readings.append(await call("shape", team=t, window=picks["window"]))
                except HTTPException as e:
                    if e.status_code == 503:
                        raise
                    failed.append(f"{t}: {e.detail}")  # one team's failure leaves the others drawn
        except HTTPException as e:
            agent_down = e.status_code == 503
            why = "" if agent_down else f"the home did not serve the team's shape: {e.detail}"
        if failed and not why:
            why = "the home did not serve the team's shape: " + "; ".join(failed)
        ctx = {
            "v": shape_view(readings, picks, sorted(teams), SHAPE_MIN_HOURS)
            if readings or not why
            else {"served": False},
            "picks": picks,
            "why": why,
            "agent_down": agent_down,
        }
        if request.query_params.get("part"):
            return templates.TemplateResponse(request, "shape_part.html", ctx)
        return templates.TemplateResponse(
            request,
            "spend.html",
            {
                **ctx,
                "part": "shape_part.html",
                "host": host_name(),
                "active": "",
                "volatile": hosts.local_host().volatile,
                "usage": {} if agent_down else await chip_usage(call, await call("list")),
                "build_chip": None if agent_down else await chip_build(call),
            },
        )

    @app.get("/spend", response_class=HTMLResponse)
    async def spend_page(request: Request):
        """design §4.5 screen 13 / §4.5a **Spend page** (TD-818, built by TD-832): the seat ledger's reading
        over one window, period and team, shaped by `ui.spend.spend_view`. `part=1` is the body alone,
        which a pick re-reads in place. `view=shape` is the Shape view (`shape_page`, TD-835)."""
        picks = spend_picks(request.query_params)
        if picks["view"] == "shape":
            return await shape_page(request, picks)
        agent_down, got, why = False, None, ""
        try:
            got = await spend_reading(picks)
        except HTTPException as e:
            if e.status_code == 503:
                agent_down = True
            elif e.status_code == 400 and picks["at"]:  # a period the ledger does not hold: the current one, said
                why = f"{e.detail} — the current period is drawn"
                picks["at"] = ""
                with contextlib.suppress(HTTPException):
                    got = await spend_reading(picks)
            else:
                why = f"the home did not serve the seat ledger: {e.detail}"  # an older home: no `seats` RPC
        fleet: list[dict[str, Any]] = []
        all_teams: list[str] = []
        titles: dict[str, str] = {}
        if got is not None:
            with contextlib.suppress(HTTPException):
                fleet = await call("list")
            teams_of = got.get("teams") or []
            if picks["team"]:  # a team's reading lists its own row alone: the chips are All's
                with contextlib.suppress(HTTPException):
                    teams_of = (await spend_reading({**picks, "team": ""})).get("teams") or []
                with contextlib.suppress(HTTPException):
                    titles = titles_of(await call("queue"))
            all_teams = [str(t["team"]) for t in teams_of if t.get("team") not in (SPEND_INTERACTIVE, SPEND_OUTSIDE)]
        ctx = {
            "v": spend_view(got, picks, fleet=fleet, all_teams=all_teams, titles=titles, today=datetime.now().date()),
            "picks": picks,
            "why": why,
            "agent_down": agent_down,
        }
        if request.query_params.get("part"):
            return templates.TemplateResponse(request, "spend_part.html", ctx)
        return templates.TemplateResponse(
            request,
            "spend.html",
            {
                **ctx,
                "host": host_name(),
                "active": "",
                "volatile": hosts.local_host().volatile,
                "usage": {} if agent_down else await chip_usage(call, fleet),
                "build_chip": None if agent_down else await chip_build(call),
            },
        )

    @app.get("/find-settings.js")
    async def find_settings_js():
        """The settings pages' find catalogue (§4.5a *Settings area: find*, TD-4127): fixed text in the source."""
        return Response(find_mod.script(), media_type="text/javascript")

    @app.get("/tools", response_class=HTMLResponse)
    async def tools_page(request: Request):
        """design §4.2b *The page*, §4.5 screen 14 **Tools** (TD-1953, built by TD-1973): the coding tools on the home's
        host, from the host agent's kept `tools` read — a card per supported tool found, its version and found rows,
        then *Not ready to run here*. Before the switch-over no accounts or logins are drawn; on a switched host each
        card draws its accounts and logins as a tree (`login_tree`, TD-1974). After the home's, a part per node of its
        `hosts.yml`, from the node's last report (`node_part`, TD-2767)."""
        agent_down, got, why = False, None, ""
        try:
            got = await call("tools")
        except HTTPException as e:
            agent_down = e.status_code == 503
            why = "" if agent_down else f"the host agent did not serve its tools: {e.detail}"  # an older agent
        weights: dict[str, Any] = {}
        max_age: str | None = None
        if got is not None and got.get("switched"):
            try:  # prices' fill-in (§4.2b *A login's Settings*): an older agent or none drawn is no fill-in
                read = await call("settings")
            except HTTPException:
                read = {}
            weights = (read.get("spend") or {}).get("weights") or {}
            # *trust a reading for* in the head (§4.5a *Tools page: trust a reading for*, §4.5 screen 16 *What moves*)
            max_age = str((read.get("usage") or {}).get("max_age") or "") if read else None
        nodes: list[dict[str, Any]] = []
        kept: list[dict[str, Any]] = []
        if got is not None:
            of_nodes = await node_tools(call)
            if got.get("switched") and not await asyncio.to_thread(hosts.is_node):
                # *Kept reserves* (§4.2b, TD-3214), on the home's page alone: a node holds no other node's report, and
                # its `settings.yml` is the home's replica, so a **Clear** there would reach the home's reserve. The
                # `gate` reply's accounts with a reserve and no gauge on the page, each read from its `on`; the reads
                # are taken before the parts are drawn from them
                try:
                    gate = (await call("gate")).get("accounts") or {}
                except HTTPException:
                    gate = {}
                drawn = setmod.tools_accounts(got, [r for _, r in of_nodes])
                kept = setmod.kept_reserves(gate, drawn, got, of_nodes)
            tools_part(got, str(Path.home()), weights)
            got["read_ago"] = _age(got.get("read_at"), datetime.now(UTC)) or "0s"
            nodes = [node_part(name, r, weights) for name, r in of_nodes]
            drawn_parts = [got, *(n["t"] for n in nodes if "t" in n)]
            gauges_once(drawn_parts)
            unattended_once(drawn_parts, str(got.get("host") or host_name()))
        return templates.TemplateResponse(
            request,
            "tools.html",
            {
                "t": got,
                "nodes": nodes,
                "kept": kept,
                "max_age": max_age,
                "why": why,
                "agent_down": agent_down,
                "host": host_name(),
                "active": "Settings",
                "volatile": hosts.local_host().volatile,
                "usage": {} if agent_down else await chip_usage(call),
                "build_chip": None if agent_down else await chip_build(call),
            },
        )

    @app.get("/briefs", response_class=HTMLResponse)
    async def briefs_page(request: Request):
        """§4.5a *Briefs page* (TD-2055): the standard briefs read-only, and the person's own with Save and Delete."""
        agent_down, own, why = False, [], ""
        try:
            own = (await call("briefs")).get("briefs") or []
        except HTTPException as e:
            agent_down = e.status_code == 503
            why = "" if agent_down else f"the host agent did not serve the briefs: {e.detail}"
        return templates.TemplateResponse(
            request,
            "briefs.html",
            {
                "standard": [_brief_row(b) for b in flow3.standard_briefs()],
                "own": [_brief_row(b) for b in own if isinstance(b, dict)],
                "kinds": ("design", "build", "review", "audit"),
                "dir": _shown_folder(str(briefs.org_dir()), str(Path.home())) + "/",
                "why": why,
                "agent_down": agent_down,
                "host": host_name(),
                "active": "Settings",
                "volatile": hosts.local_host().volatile,
                "usage": {} if agent_down else await chip_usage(call),
                "build_chip": None if agent_down else await chip_build(call),
            },
        )

    @app.post("/api/briefs/save")
    async def briefs_save(request: Request):
        """§4.5a *Briefs page*: **Save** and **Delete**, through `brief_save`, the person's own act (TD-2055)."""
        b = await body_of(request)
        version = b.get("version") or None
        return await call(
            "brief_save",
            name=str(b.get("name") or ""),
            kind=str(b.get("kind") or ""),
            text=str(b.get("text") or ""),
            version=str(version) if version else None,
            delete=b.get("delete") is True,
        )

    @app.get("/flows", response_class=HTMLResponse)
    async def flows_page(request: Request):
        """§4.9c *The Flows page*, §4.5a (TD-2054): the page is drawn in the browser from this one read."""
        agent_down, data, why = False, {"flows": [], "models": [], "briefs": {}, "max_moves": 25}, ""
        try:
            data = await call("flows")
        except HTTPException as e:
            agent_down = e.status_code == 503
            why = "" if agent_down else f"the host agent did not serve the flows: {e.detail}"
        return templates.TemplateResponse(
            request,
            "flows.html",
            {
                "data": data,
                "why": why,
                "agent_down": agent_down,
                "host": host_name(),
                "active": "Settings",
                "volatile": hosts.local_host().volatile,
                "usage": {} if agent_down else await chip_usage(call),
                "build_chip": None if agent_down else await chip_build(call),
            },
        )

    @app.post("/api/flows/check")
    async def flows_check(request: Request):
        """§4.5a *Does it flow?*: the check's words and the file Save would write, for the flow the page holds."""
        b = await body_of(request)
        version = b.get("version") or None
        return await call(
            "flow_check", name=str(b.get("name") or ""), doc=b.get("doc"), version=str(version) if version else None
        )

    @app.post("/api/flows/save")
    async def flows_save(request: Request):
        """§4.5a *Flows page*: **Save** and **Delete**, through `flow_save`, the person's own act (TD-2054)."""
        b = await body_of(request)
        version, renames = b.get("version") or None, b.get("renames")
        return await call(
            "flow_save",
            name=str(b.get("name") or ""),
            text=str(b.get("text") or ""),
            version=str(version) if version else None,
            renames=renames if isinstance(renames, dict) else None,
            delete=b.get("delete") is True,
        )

    def _on_node(body: dict[str, Any]) -> dict[str, Any]:
        """Where a Tools page press was made in a node's part, the RPC's `host` and the wait its act needs: the node
        reads its tools again and reports before it answers (§4.2b *A change is sent to the node*, TD-2768)."""
        host = str(body.get("host") or "")
        return {"host": host, "_timeout": feedback.WAIT} if host else {}

    @app.post("/api/tools/check")
    async def tools_check(request: Request):
        """§4.5a *Tools page: Check again* (TD-1973): `tools_check`, the person's own act — this host's tools read
        again and kept, or in a node's part `{host}`'s (TD-2768); the page draws it afresh."""
        return await call("tools_check", **_on_node(await body_of(request)))

    @app.post("/api/tools/install")
    async def tools_install(request: Request):
        """§4.5a *Tools page: Install* (TD-1973): `{tool}` → `tools_install`, the tool's install shell with its install
        command typed and not run (§4.2b *The tools shell*, TD-1972); the page opens its Focus."""
        body = await body_of(request)
        return await call("tools_install", tool=str(body.get("tool") or ""))

    @app.get("/api/tools/shell/{sid}")
    async def tools_shell(sid: str):
        """§4.5a *Focus: a login's tools shell* (TD-3822): its line as the `tools` read has it now, which the host agent
        refreshes every few seconds while the shell is open (§4.2b); empty where there is none."""
        return tools_shell_line(await call("tools"), sid) or {}

    @app.post("/api/tools/login/{verb}")
    async def tools_login(verb: str, request: Request):
        """§4.5a *Tools page: a login* (TD-1974): a login's controls, each the person's own act (`mail.PERSON_ONLY`)
        calling its `ao login` verb (§4.2b *Controls and verbs*) — ✎ `label`, **Name its account** `account`,
        **Edit note** `note`, **Forget this login** `forget`, and **Sign in**, **Sign in again** and **Open a shell
        here** `shell`, whose tools shell the page then opens. A write sends back the login's `version` the page
        read, so one over a newer entry is refused (*changed since this page read it — reload*). From a node's part
        each but `shell` carries its `host` (TD-2768)."""
        body = await body_of(request)
        at = _on_node(body)
        login, version = str(body.get("login") or ""), body.get("version") or None
        if verb == "shell":
            return await call("login_shell", login=login)
        if verb == "label":
            return await call("login_label", login=login, label=body.get("label") or None, version=version, **at)
        if verb == "note":
            return await call("login_note", login=login, text=body.get("text") or None, version=version, **at)
        if verb == "account":
            account = str(body.get("account") or "")
            return await call("login_account", login=login, account=account, version=version, **at)
        if verb == "forget":
            return await call("login_forget", login=login, version=version, **at)
        if verb == "settings":  # one write a key, the first sending the version read (§4.2b *Controls and verbs*)
            changes = body.get("changes") if isinstance(body.get("changes"), dict) else {}
            writes = settings_writes(changes, body.get("billing") or None)
            saved: list[str] = []
            for k, v in writes:
                try:
                    await call("login_set", login=login, key=k, value=v, version=None if saved else version, **at)
                except HTTPException as e:
                    if not saved:
                        raise
                    raise HTTPException(e.status_code, f"{e.detail} ({', '.join(saved)} saved)") from None
                saved.append(k)
            return {"saved": saved}
        raise HTTPException(404, f"no login control {verb!r}")

    @app.post("/api/tools/unattended")
    async def tools_unattended(request: Request):
        """§4.5a *Tools page: Allow, Withdraw* (TD-3613): `{tool, lacks}` → `set_settings {unattended_ok}`, the
        person's own act — `lacks` all the tool lacks as the page read it, empty to withdraw. A refusal is the host
        agent's words."""
        body = await body_of(request)
        lacks = body.get("lacks")
        if not isinstance(lacks, list):
            raise HTTPException(400, "lacks is a list")
        return await call("set_settings", unattended_ok={"tool": str(body.get("tool") or ""), "lacks": lacks})

    @app.post("/api/tools/add")
    async def tools_add(request: Request):  # noqa: C901 — TD-3732
        """§4.5a *Tools page: + Add login*, *Add on a found row* (TD-1974, TD-3822): `{tool, name, path, account,
        billing, prices, amount, window}` → `login_add` with the billing and prices, a refusal of either adding nothing,
        then, where an amount is given, `set_settings` of it as the account's reserve on that window; the person's own
        act — a `path` that is the tool's home is used, an empty or missing one made one, and with none the adapter
        suggests the folder from the name; a login whose folder was made has its tools shell opened for Sign in
        (`shell` in the reply), whose Focus the page then opens. On a node (`host`, TD-2768) no shell opens, and the
        billing and prices are `login_set` after the add, since an older node's `login_add` takes neither, and an
        amount is refused first: the home sets a reserve only on an account it has seen. What is
        refused after the login was added is a 400 naming the login as added — or, where its tools shell opened,
        `billing_error` in the reply, so the page still goes to its Focus."""
        body = await body_of(request)
        at = _on_node(body)
        text = {k: str(body.get(k) or "").strip() for k in ("billing", "prices", "amount", "window")}
        if text["billing"] != "metered" and (text["prices"] or text["amount"]):
            raise HTTPException(400, "prices and an amount are a metered login's: choose metered billing")
        writes = settings_writes({k: text[k] for k in ("billing", "prices") if text[k]}, None)
        amount = text["amount"]
        if amount:
            if re.fullmatch(r"[\d,]+(\.\d+)?", amount):
                amount = f"${amount}"
            if at:  # the home has not seen the account of a login a node is only now adding, so it holds no reserve
                raise HTTPException(400, "on a node, set the amount with keep back once the login is signed in")
            try:
                settings_mod.parse_amount(amount)
            except ValueError as e:
                raise HTTPException(400, str(e)) from None
            if amount.startswith("$") and not text["prices"]:
                raise HTTPException(400, "an amount in dollars needs prices: with none, only tokens are counted")
            if text["window"] not in spend_mod.LABELS:
                raise HTTPException(400, f"an amount is for a {', '.join(spend_mod.LABELS)}")
        params = {k: str(body.get(k) or "").strip() or None for k in ("name", "path", "account")}
        got = await call("login_add", tool=str(body.get("tool") or ""), **params, **({} if at else dict(writes)), **at)
        if not isinstance(got, dict) or not got.get("login"):
            return got
        what = "billing was"
        try:
            for k, v in writes if at else ():
                what = "billing was" if k == "billing" else "prices were"
                await call("login_set", login=got["login"], key=k, value=v, **at)
            if amount:
                what = "amount was"
                account = str(got.get("account") or got["login"])
                await call("set_settings", account=account, reserves={text["window"]: amount})
        except HTTPException as e:  # the login stands; the refusal is drawn in place, as Settings'
            words = f"{got['login']} was added, but its {what} not set: {e.detail}"
            if (got.get("shell") or {}).get("id"):  # its Sign in shell opened: the page shows these, then goes
                return {**got, "billing_error": words}
            raise HTTPException(e.status_code, words) from None
        return got

    @app.post("/api/tools/account/label")
    async def tools_account_label(request: Request):
        """§4.5a *Tools page: an account* (TD-1974): ✎ on an account → `account_label`, a label only, its key fixed;
        an empty one clears it. The account's `version` as the page read it goes with it."""
        body = await body_of(request)
        return await call(
            "account_label",
            key=str(body.get("key") or ""),
            label=body.get("label") or None,
            version=body.get("version") or None,
            **_on_node(body),
        )

    def _or_none(got: Any) -> Any:
        return None if isinstance(got, HTTPException) else got

    @app.get("/teams")
    async def teams_first():
        """`/teams` opens the first team of the tabs' order (§4.9d *The page*, TD-2059)."""
        try:
            held = (await call("settings")).get("switched_teams")
        except HTTPException:  # the tabs a definition gives, with the host agent away
            held = None
        tabs = setmod.team_tabs(org_here()[0].teams, held)
        return RedirectResponse(f"/teams/{quote(tabs[0], safe='')}" if tabs else "/teams/-", status_code=303)

    @app.post("/api/teams/{name}/set")
    async def team_set(name: str, request: Request):
        """§4.5a *Team page* (TD-2060): the label, the login list, a stage's number or the team limit, each the
        person's own act and version-checked by the host agent (`team_set`). Only what the page sent is passed on."""
        body = await body_of(request)
        keys = ("label", "logins", "at_once", "most", "clear", "version")
        return await call("team_set", team=name, **{k: body[k] for k in keys if k in body})

    @app.get("/api/teams/{name}/switch-preview")
    async def team_switch_preview(name: str, flow: str = ""):
        """§4.5a *Team page: the switch preview* (TD-2062): what a switch to `flow` does to each of the team's open
        stage records, read only (`team_switch_preview`); with no flow, the pick alone."""
        return await call("team_switch_preview", team=name, **({"flow": flow} if flow else {}))

    @app.post("/api/teams/{name}/switch")
    async def team_switch(name: str, request: Request):
        """§4.5a *Team page: the switch preview*: **Switch now** (TD-2062), `team_switch {team, flow, version}`, the
        person's own act, at the version the page was drawn at."""
        body = await body_of(request)
        return await call("team_switch", team=name, **{k: body[k] for k in ("flow", "version") if k in body})

    @app.post("/api/teams/new")
    async def team_new(request: Request):
        """§4.5a *Team page: + New team* (TD-2063): `{name, label?, repo, host, flow}`, the person's own act."""
        body = await body_of(request)
        return await call("team_new", **{k: body[k] for k in ("name", "label", "repo", "host", "flow") if k in body})

    @app.post("/api/teams/{name}/delete")
    async def team_delete(name: str, request: Request):
        """§4.5a *Team page: Delete* (TD-2063): the person's own act, at the version the page was drawn at, sent as an
        operation (§4.4 *A press is an operation*, TD-4309)."""
        body = await body_of(request)
        got = await call("team_delete", team=name, version=body.get("version"), **_press_args(body))
        return _still_running(got) or got

    @app.post("/api/builtins/new")
    async def builtins_new(request: Request):
        """§4.5a *Built-in seats page: + New set* (TD-2066): `{name, label?}`, the person's own act."""
        body = await body_of(request)
        return await call("builtins_new", **{k: body[k] for k in ("name", "label") if k in body})

    @app.get("/api/repos/{name}/homes")
    async def repo_homes_preview(name: str, take_over: str, to: str = ""):
        """What a **Take over…**'s second press says (§4.5a *Repo page: other homes*, §4.4c *A home that is gone*)."""
        return (await call("repo_homes", repo=name, take_over=take_over, to=to))["preview"]

    @app.post("/api/repos/{name}/homes")
    async def repo_homes_act(name: str, request: Request):
        """§4.5a *Repo page: other homes*: `{act: take_over | shared_here, take_over, to}`, the person's own act, sent
        as an operation (§4.4 *A press is an operation*)."""
        body = await body_of(request)
        act = (
            {"shared_here": True}
            if body.get("act") == "shared_here"
            else {"take_over": str(body.get("take_over") or ""), "to": str(body.get("to") or "")}
        )
        got = await call("repo_homes_act", repo=name, **act, **_press_args(body))
        return _still_running(got) or got

    @app.post("/api/repos/{name}/about")
    async def repo_about(name: str, request: Request):
        """§4.5a *Repo page: the description* (§4.9f *The accounts*, TD-3634): `{about}`, the person's own act."""
        body = await body_of(request)
        return await call("repo_about", repo=name, about=str(body.get("about") or ""))

    @app.post("/api/builtins/repo")
    async def repo_builtins(request: Request):
        """§4.5a *Built-in seats page: repos* (TD-2066): `{repo, set, version}`, the person's own act."""
        body = await body_of(request)
        return await call("repo_builtins", **{k: body[k] for k in ("repo", "set", "version") if k in body})

    @app.post("/api/builtins/{name}/set")
    async def builtins_set(name: str, request: Request):
        """§4.5a *Built-in seats page* (TD-2066): a set's label, models or logins, at the page's version."""
        body = await body_of(request)
        return await call(
            "builtins_set", set=name, **{k: body[k] for k in ("label", "models", "logins", "version") if k in body}
        )

    @app.post("/api/builtins/{name}/delete")
    async def builtins_delete(name: str, request: Request):
        """§4.5a *Built-in seats page: Delete* (TD-2066): the person's own act, at the page's version."""
        body = await body_of(request)
        return await call("builtins_delete", set=name, version=body.get("version"))

    @app.get("/builtins")
    async def builtins_first():
        """`/builtins` opens `default` (§4.9d *The page*)."""
        return RedirectResponse("/builtins/default", status_code=303)

    @app.get("/builtins/{name}", response_class=HTMLResponse)
    async def builtins_page(request: Request, name: str):
        """A built-in set's page (§4.9d *The built-in seats and their page*, TD-2066): a person's own page, drawn from
        the one read `ao builtins show` prints; before the cut-over it says so in place of its bands."""

        async def read(method: str, **params: Any) -> Any:
            try:
                return await call(method, **params)
            except HTTPException as e:
                return e

        show, info = await asyncio.gather(read("builtins_show", set=name), read("host"))
        down = any(isinstance(r, HTTPException) and r.status_code == 503 for r in (show, info))
        notes: list[str] = []
        if isinstance(show, HTTPException) and not down:
            if str(show.detail).startswith("no built-in set"):
                raise HTTPException(404, str(show.detail))
            notes.append(str(show.detail))
        b = None if isinstance(show, HTTPException) else setmod.builtins_page(show)
        info = {} if isinstance(info, HTTPException) else info
        return templates.TemplateResponse(
            request,
            "builtins.html",
            {
                "b": b,
                "notes": notes,
                "agent_down": down,
                "host": host_name(),
                "active": "Settings",
                "volatile": hosts.local_host().volatile,
                "usage": {} if down else await chip_usage(call),
                "build_chip": None if down else await chip_build(call, info or None),
            },
        )

    @app.get("/teams/{team}", response_class=HTMLResponse)
    async def team_page(request: Request, team: str):  # noqa: C901 — TD-3732
        """A team's page, before the cut-over (§4.9d *Before and after the cut-over*, TD-2059): the head and **When it
        runs**, on today's keys and `set_settings` writes (`/api/settings/teams`)."""

        async def read(method: str, **params: Any) -> Any:
            try:
                return await call(method, **params)
            except HTTPException as e:
                return e

        org = org_here()[0]
        profiles, default, notes = await asyncio.to_thread(settings_profiles)
        got, info, fleet, readings = await asyncio.gather(
            read("settings", profiles=list(profiles)),
            read("host"),
            read("list"),
            read("repos", omit=[*REPOS_OMIT_PAGE, "completed"]),
        )
        down = any(isinstance(r, HTTPException) and r.status_code == 503 for r in (got, info))
        notes = [*notes, *(str(r.detail) for r in (got, info) if isinstance(r, HTTPException) and r.status_code != 503)]
        teams_unread = isinstance(got, HTTPException)  # a team held only in settings cannot be told from no team
        got = {} if teams_unread else got
        info = {} if isinstance(info, HTTPException) else info
        fleet = [] if isinstance(fleet, HTTPException) else fleet
        readings = {} if isinstance(readings, HTTPException) else readings
        held = got.get("switched_teams") or {}
        tabs = setmod.team_tabs(org.teams, held)
        team_unread = teams_unread and team not in tabs and team != "-"
        if team_unread:
            tabs = [*tabs, team]
        elif team not in tabs and not teams_unread and (tabs or team != "-"):
            raise HTTPException(404, f"no team {team!r}: the org defines {', '.join(tabs) or 'none'}")
        switched = None
        if team in held:  # the head, logins and numbers from the one read `ao team show` prints (§4.9d)
            show, tools, pick = await asyncio.gather(
                read("team_show", team=team), read("tools"), read("team_switch_preview", team=team)
            )
            if isinstance(show, HTTPException):
                notes = [*notes, f"the team could not be read: {show.detail}"]
            else:
                if show.get("on_node"):  # the node's last report, the one the reading was made of (TD-2769)
                    tools = await read("tools", host=str(show.get("host") or ""))
                switched = setmod.switched_team(show, None if isinstance(tools, HTTPException) else tools)
                switched.update(setmod.flow_pick(pick, switched["flow"]))
                rule = ((got.get("teams") or {}).get(team) or {}).get("schedule")
                switched["schedule"] = setmod.switched_schedule(rule, switched)
        # the tabs' cannot-run dots (§4.9d *The page*), the cheap read `ao org` makes; one unread draws no dot
        shows = await asyncio.gather(*(read("team_show", team=x, entries=False) for x in held))
        dots = {
            x: str(s["cannot_run"])
            for x, s in zip(held, shows, strict=True)
            if isinstance(s, dict) and s.get("cannot_run")
        }
        by_repo = setmod.repo_teams(org.teams, held)
        if switched is not None:
            # counted as Start's refusal counts them, the switched teams alone (TD-2670)
            switched["undeclared"] = setmod.undeclared(
                team, str(switched.get("repo") or ""), setmod.repo_teams({}, held), readings
            )
        cut = got.get("cut_over")
        new_team = None
        if cut:  # **+ New team** is drawn disabled until the cut-over's marker (§4.9d *Before and after the cut-over*)
            listed = await read("flows")
            flows = [] if isinstance(listed, HTTPException) else [str(f["name"]) for f in listed.get("flows") or ()]
            info = await read("host")
            held_by = {} if isinstance(info, HTTPException) else info.get("homes") or {}
            new_team = setmod.new_team_form(org, by_repo, repo_roots(readings), flows, host_name(), readings, held_by)
        card, head, group = None, None, None
        if team in org.teams or team in held:
            names = repo_roots(readings) if team in held else {}
            card = setmod.team_cards(
                {team: org.teams.get(team)},
                got.get("teams"),
                sessions=fleet,
                repos=readings,
                host=info,
                profiles=profiles,
                default=default,
                labels=got.get("labels"),
                roots={team: names.get(held[team], "")} if team in held else None,
            )[0]
        if team in org.teams:
            seats, waits = await h.seats_of(fleet), await h.person_waits()
            rows = await h.team_rows(fleet)
            views = [view(s, fleet, seats=seats, repos=readings, waits=waits) for s in fleet]
            # the flows too: Start's confirm names the definition's renames and removals, as the card's does (§4.5a)
            groups = team_groups(views, rows, readings, flows=await h.flow_views(fleet, org)) or []
            group = next((g for g in groups if g.get("team") == team), None)
            head = setmod.team_head(team, org.teams[team], group, host_name())
        return templates.TemplateResponse(
            request,
            "team.html",
            {
                "t": card,
                "sw": switched,
                "is_switched": team in held,
                "cut_over": cut,
                "new_team": new_team,
                "dots": dots,
                "team": team if team in tabs else None,
                "teams_unread": teams_unread,
                "team_unread": team_unread,
                "head": head,
                "group": group,
                "tabs": tabs,
                "notes": notes,
                "agent_down": down,
                "host": host_name(),
                "active": "Settings",
                "volatile": hosts.local_host().volatile,
                "usage": {} if down else await chip_usage(call),
                "build_chip": None if down else await chip_build(call, info or None),
                "set_at": str(info.get("home") or hosts.home_name()) if info.get("mode") == "node" else "",
            },
        )

    @app.get("/settings", response_class=HTMLResponse)
    async def settings_view(request: Request):
        agent_down, got, usage, info, why = False, {}, {}, {}, ""
        fleet: list[dict[str, Any]] = []
        readings: dict[str, Any] = {}

        async def read(method: str, **params: Any) -> Any:
            try:
                return await call(method, **params)
            except HTTPException as e:
                return e

        # `profiles.yml` first, on a worker thread: the `settings` read takes its names, answering each
        # one's window labels for the **schedule** field's window pick (§4.5a *Settings page: Teams*, TD-1346)
        profiles, default, profile_notes = await asyncio.to_thread(settings_profiles)
        # Every read the page makes at once (§4.5 *Page loads*, TD-884): the RPCs, none waiting on
        # another, and this host's other files on a worker thread, so the loop is not held by a YAML load
        first, local_files, _ = await asyncio.gather(
            settings_asked(read, list(profiles)),
            asyncio.to_thread(settings_files),
            h.read_who(request),  # its own standing, beside them (TD-4825)
        )
        for i, r in enumerate(first[:3]):
            if isinstance(r, HTTPException):  # the first of the three refused is the page's, as read in turn
                if r.status_code != 503:
                    why = str(r.detail)  # an agent that refuses the read: its words, the files still drawn
                else:
                    agent_down = True
                break
            if i == 0:
                got = r
            elif i == 1:
                usage = r
            else:
                info = r
        # the fleet and the repo readings, which an older agent or a down link may refuse — the settings are still drawn
        if not isinstance(first[3], HTTPException):
            fleet = first[3]
        if not isinstance(first[4], HTTPException):
            readings = first[4]
        # the chip's own reads, handed over where they answered (a refusal: the chip reads it again)
        chip_reads = {
            k: None if isinstance(r, HTTPException) else r
            for k, r in (("usage", first[1]), ("gate", first[5]), ("host", first[2]))
        }
        own = None if isinstance(first[6], HTTPException) else first[6]
        # a switched home draws no Usage section: every reserve is the Tools page's, beside its gauge or under *Kept
        # reserves* (§4.5 screen 16 *What moves*, TD-3208, built by TD-3214)
        usage_moved = setmod.tools_accounts(own) is not None
        accounts, on_file = got.get("usage_accounts"), profiles
        org, local = local_files["org"], local_files["local"]
        notes: list[str] = [why] if why else []
        notes += profile_notes + local_files["notes"]
        node = (info or {}).get("mode") == "node"
        uiconf.set_read(got or None)
        term = setmod.you(got.get("person"))
        # what the page makes after its reads, each part under a step of its own (TD-4825)
        # the promote block is read at main's head, a `git show` where main moved (TD-2339, TD-4825): off the loop
        with timing.step("repo_cards"):
            repo_cards = await asyncio.to_thread(
                setmod.repo_cards,
                local_files["repos"],
                got.get("repos"),
                (info or {}).get("pulls"),
                readings,
                (info or {}).get("promotes"),
            )
        # **Director** (§4.5a, §4.9b *A level the person sets*, TD-662): drawn where org.yml defines it; the
        # layers' listing may run agent-cadence, so off the loop
        with timing.step("director"):
            director = await asyncio.to_thread(
                setmod.director_card,
                org.director is not None,
                got.get("director"),
                local_files["repos"],
                repo_roots(readings),
                # the seat's name as `ao status` lists it, else the org's fixed one (§4.9b, TD-3131)
                setmod.director_grants(readings, director_mod.seat_name(fleet) or orgmod.DIRECTOR_NAME),
                None if node else (info or {}).get("prefs"),
            )
        with timing.step("chips"):
            usage_chip = (
                {} if agent_down else await chip_usage(call, fleet, usage=chip_reads["usage"], gate=chip_reads["gate"])
            )
            build = None if agent_down else await chip_build(call, chip_reads["host"])
        flows = await asyncio.to_thread(team_flows, org)  # its own step, `flows`
        with timing.step("view"):
            context = {
                "usage_cards": [] if usage_moved else setmod.usage_cards(on_file, accounts, usage),
                "usage_moved": usage_moved,
                # past the cut-over the Teams section is not drawn (§4.5 screen 16 *What moves*, TD-2903)
                "cut_over": bool(got.get("cut_over")),
                "max_age": str((got.get("usage") or {}).get("max_age") or ""),
                # **settle** (§4.5a *Settings page: settle*, TD-710): the install's map as the field writes it
                "settle": settle_mod.text_of(got.get("settle")),
                "settle_default": settle_mod.text_of(settle_mod.DEFAULT),
                # **keep ended sessions** (§4.5a, §5 `unattended_keep`, TD-3026): empty while the built-in holds
                **setmod.keep_card(got.get("unattended_keep")),
                # **weights** (§4.5a *Settings page: Usage*, TD-832): the prices the seat pass weighs at
                "weights": setmod.weights_card((got.get("spend") or {}).get("weights")),
                "profiles_file": str(profiles_mod.profiles_file()),
                "teams": setmod.team_cards(
                    org.teams,
                    got.get("teams"),
                    sessions=fleet,
                    repos=readings,
                    flows=flows,
                    host=info,
                    profiles=profiles,
                    default=default,
                    labels=got.get("labels"),
                ),
                "repos": repo_cards,
                # **Sweep** (§4.5a, §4.9b *The switch*, TD-1091): the switch and a line per registered checkout
                "sweep": setmod.sweep_card(got.get("sweep"), local_files["repos"], fleet, readings, profiles),
                "director": director,
                "you": term,
                # not drawn on a node, or where the read was refused (an older home knows no such call)
                "personal": None if node or isinstance(first[7], HTTPException) else first[7],
                # **Telegram** (§4.5a **You**, §4.10; TD-319 slice 3): the last send is the home's alone
                "telegram": setmod.telegram(
                    got.get("notify"), None if node else (info or {}).get("notify"), reach=got.get("reach")
                ),
                # **Push** (§4.5a **You**, §4.10 *Told on the home-screen app too*; TD-1305): the home's alone
                "push": setmod.push_card(
                    got.get("notify"),
                    None if node else (info or {}).get("push"),
                    node=node,
                    home=str((info or {}).get("home") or hosts.home_name()),
                    reach=got.get("reach"),
                ),
                "browser_keys": setmod.BROWSER_KEYS,
                "host_card": local_files["host_card"],
                # **suites at once** (§4.5a *Settings page*, §6 *Suites at once*, TD-2591): the home's host card alone
                "suites": setmod.suites_card(got.get("suites")),
                "profile_cards": setmod.profile_cards(profiles, default),
                "org_cards": setmod.org_cards(org, cut_over=bool(got.get("cut_over"))),
                "files": {
                    "settings": str(got.get("file") or ""),
                    "profiles": str(profiles_mod.profiles_file()),
                    "hosts": str(hosts.hosts_file()),
                    "org": str(org.path or orgmod.org_file()),
                },
                "reads": setmod.FILES,
                "set_at": str((info or {}).get("home") or hosts.home_name()) if node else "",
                "notes": notes,
                "migrate": [str(m) for m in got.get("migrate") or []],
                # §4.9b *The person's written rules* (TD-641): what the host refused of `permissions:`
                "permissions_malformed": [str(m) for m in (got.get("permissions") or {}).get("malformed") or []],
                "editor_note": uiconf.open_in().error,
                "host": host_name(),
                "active": "Settings",
                "agent_down": agent_down,
                "volatile": local.volatile,
                "usage": usage_chip,
                "build_chip": build,
            }
        return templates.TemplateResponse(request, "settings.html", context)

    async def settings_asked(read: Callable[..., Awaitable[Any]], profiles: list[str]) -> list[Any]:
        """The Settings page's reads of the home, asked at once (§4.5 *The Settings page's own time*, TD-4780), each
        its answer or its refusal. The fourth is the sessions: as the rows' last build kept them, so `list` is asked
        only where none are kept, or, once `settings` has answered, on a home not cut over, whose **balance** numbers
        read more of a record than is kept."""
        kept = h.kept_records()

        async def sessions() -> Any:
            return kept if kept is not None else await read("list")

        # this `settings` read counts as the one `person_settings` makes: marked as it begins, so a write made
        # meanwhile still makes the next page read again
        was, began = h.settings_at["at"], time.monotonic()
        h.settings_at["at"] = began
        got = list(
            await asyncio.gather(
                read("settings", profiles=profiles),
                read("usage"),
                read("host"),
                sessions(),
                read("repos", omit=list(REPOS_OMIT_SETTINGS)),  # what no card draws stays at the home
                read("gate"),  # the usage chip's lines, handed to it
                read("tools"),  # a switched home's accounts, whose reserves are the Tools page's (TD-1975)
                read("personal_read"),  # the *Personal repo* card (§4.9f, TD-3640), the home's alone
            )
        )
        if isinstance(got[0], HTTPException):
            if h.settings_at["at"] == began:
                h.settings_at["at"] = was  # no answer: the next page makes its own read, the last answer stands
        elif kept is not None and not got[0].get("cut_over"):
            got[3] = await read("list")
        return got

    def settings_profiles() -> tuple[dict[str, Any], str, list[str]]:
        """The Settings page's `profiles.yml` (§4.5 *Page loads*, TD-1346): read ahead of the page's RPCs,
        whose `settings` read takes the names, timed as `files`. A malformed file is a note, never a 500."""
        with timing.step("files"):
            try:
                profiles, default = profiles_mod.load(with_logins=False)
            except ValueError as e:
                return {}, "", [str(e)]
            return dict(profiles), default, []

    def settings_files() -> dict[str, Any]:
        """The Settings page's other reads of this host's own files (§4.5 *Page loads*, TD-884) — the org
        and every repo's `teams:`, `hosts.yml` and the repos registry — timed as `files`, on a worker
        thread beside the page's RPCs."""
        with timing.step("files"):
            org, org_notes = org_here()
            local = hosts.local_host()
            return {
                "org": org,
                "notes": org_notes,
                "local": local,
                "repos": local.repos(),
                "host_card": setmod.host_card(
                    setmod.local_entry(hosts.hosts_file()), local, hosts.home_name(), hosts.nodes()
                ),
            }

    async def body_of(request: Request) -> dict[str, Any]:
        got = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        if not isinstance(got, dict):
            raise HTTPException(400, "send a JSON object")
        return got

    def answer(got: Any) -> JSONResponse:
        h.settings_at["at"] = 0.0  # the next page reads the person's settings again (TD-174)
        h.counts.stir()  # the board's horizon is the person's setting: the counts move with it (TD-616)
        return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})

    @app.post("/api/settings/usage")
    async def settings_usage(request: Request):
        """§4.5a *Settings page: Usage* → **Save** on an account's card (TD-1610): `{account, reserves: {label:
        text}}`, each text in `ao gate`'s forms (`30`, `10/day`, empty to clear; on a metered card an
        amount, `$5` or `20M tok`) — refused in place with the same words when it is not one — then
        `set_settings {account, reserves}`, whose refusal names the billing when the kind is wrong. A
        `profile` in place of the account (a page loaded before TD-1610) is resolved to its account there."""
        body = await body_of(request)
        raw = body.get("reserves")
        if not isinstance(raw, dict) or not raw:
            raise HTTPException(400, "usage: send {account, reserves: {label: reserve}}")
        try:
            reserves = {str(k): setmod.parse_reserve_text(v) for k, v in raw.items()}
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        where = (
            {"account": str(body["account"])} if body.get("account") else {"profile": str(body.get("profile") or "")}
        )
        return answer(await call("set_settings", reserves=reserves, **where))

    @app.post("/api/settings/settle")
    async def settings_settle(request: Request):
        """§4.5a *Settings page: settle* (TD-707, built by TD-710 slice 3): `{settle: text}` — Kind and
        duration pairs, `design-first 5m`, empty for the built-in — refused in place when a pair is not
        one, then `set_settings {settle}`, the whole map replaced."""
        body = await body_of(request)
        try:
            settle = settle_mod.parse_text(str(body.get("settle") or ""))
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        return answer(await call("set_settings", settle=settle))

    @app.post("/api/settings/keep")
    async def settings_keep(request: Request):
        """§4.5a *Settings page: keep ended sessions* (TD-3026): `{unattended_keep: text}` — whole minutes, empty
        for the built-in — to `set_settings {unattended_keep}`, which refuses a value out of bounds in its words."""
        body = await body_of(request)
        return answer(await call("set_settings", unattended_keep=setmod.keep_body(body.get("unattended_keep"))))

    @app.post("/api/settings/spend")
    async def settings_spend(request: Request):
        """§4.5a *Settings page: Usage* → **weights** **Save** (TD-818, built by TD-832): `{rows: [{model,
        input, output, cache_read, cache_write}], as_of}`, the card whole — refused in place when a row is not
        one — to `set_settings {spend}`, the rows that differ from the design's default and nothing else."""
        body = await body_of(request)
        try:
            spend = setmod.weights_body(body.get("rows"), body.get("as_of"))
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        return answer(await call("set_settings", spend=spend))

    @app.post("/api/settings/sweep")
    async def settings_sweep(request: Request):
        """§4.5a *Settings page* → the **Sweep** card's **Save** (§4.9b *The switch*, TD-1091): `{on: bool,
        every, profile}`, an empty `every` or `profile` cleared — `7d` and the role's precedence — then
        `set_settings {sweep}`, whose refusal names a duration that is not one."""
        body = await body_of(request)
        if not isinstance(body.get("on"), bool):
            raise HTTPException(400, "sweep: send {on: true|false, every, profile}")
        every, profile = str(body.get("every") or "").strip(), str(body.get("profile") or "").strip()
        sweep = {"on": body["on"], "every": every or None, "profile": profile or None}
        return answer(await call("set_settings", sweep=sweep))

    @app.post("/api/settings/director")
    async def settings_director(request: Request):
        """§4.5a *Settings page* → the **Director** card's **Save** (§4.9b *A level the person sets*, TD-662): `{level,
        groom, repos: {<repo>: <level> | ""}}`, an empty `groom` cleared back to `7d` and a repo's empty pick (*as
        the org*) clearing its override — one `set_settings {director, repos}`, whose refusal names a level or a
        duration that is not one."""
        body = await body_of(request)
        level, groom = str(body.get("level") or "").strip(), str(body.get("groom") or "").strip()
        picks = body.get("repos") if isinstance(body.get("repos"), dict) else {}
        if not level:
            raise HTTPException(
                400,
                "director: send {level, groom, work, watch, delegate, merge_paths, review, digest_at, "
                "repos: {<repo>: <level> or empty}}",
            )
        repos = {str(n): {"director": {"level": str(v)} if v else None} for n, v in picks.items()}
        held: dict[str, Any] = {"level": level, "groom": groom or None}
        if "work" in body:  # the work toggle and watch every (§4.9b *The director works for the person*, TD-1934)
            held["work"] = "on" if body.get("work") in (True, "on") else "off"
            held["watch"] = str(body.get("watch") or "").strip() or None
        if "delegate" in body:  # acting for you (§4.9b *Acting by delegation*, *How the person sees the acts*)
            got = body.get("delegate")
            held["delegate"] = ([str(x) for x in got] if isinstance(got, list) else []) or None
            globs = str(body.get("merge_paths") or "").replace(",", " ").split()
            held["merge_paths"] = None if globs in ([], ["docs"]) else globs
            held["review"] = str(body.get("review") or "").strip() or None
            held["digest_at"] = str(body.get("digest_at") or "").strip() or None
        return answer(await call("set_settings", director=held, repos=repos or None))

    @app.post("/api/director/brief")
    async def director_brief():
        """§4.5a *Settings page* → the **Director** card's **Brief me** (§4.9b *Brief me*, TD-1938): `brief_me.md`
        filled with the director's brief and preferences (`director_brief.spec`), started by the host agent's
        `director_brief` as the person's own session; `{id, focus}`, the page then opening its Focus."""
        from shiftlead import director_brief as brief_me

        try:
            org, _notes = orgmod.with_repos(orgmod.load(), hosts.local_host().repos())
            got = await asyncio.to_thread(brief_me.spec, org)
        except (ValueError, teams.TeamError) as e:
            raise HTTPException(400, str(e)) from None
        s = await call("director_brief", **got)
        return {"id": s["id"], "focus": f"/focus/{s['id']}", "existing": bool(s.get("existing"))}

    @app.post("/api/settings/suites")
    async def settings_suites(request: Request):
        """§4.5a *Settings page* → **Hosts**: **suites at once**, **Save** (§6 *Suites at once*, TD-2591): `{host,
        suites: text}`, a whole number or empty for the host's own default — refused in place when it is neither —
        then `set_settings {scale: {suites: {<host>: n | null}}}`; the host agent writes the number for every suite's
        holder at once."""
        body = await body_of(request)
        host = str(body.get("host") or "").strip()
        if not host:
            raise HTTPException(400, "suites: send {host, suites}")
        try:
            n = setmod.suites_body(body.get("suites"))
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        return answer(await call("set_settings", scale={"suites": {host: n}}))

    @app.post("/api/settings/max_age")
    async def settings_max_age(request: Request):
        """§4.5a *Settings page: Usage* → **trust a reading for** (TD-233): `{max_age: text}` — an age
        (`90m`, `2h`) or `off`, empty clearing it back to the hour — to `set_settings {usage}`, whose
        refusal names the bounds."""
        body = await body_of(request)
        text = str(body.get("max_age") or "").strip()
        return answer(await call("set_settings", usage={"max_age": text or None}))

    def team_flows(org: orgmod.Org) -> dict[str, list[dict[str, Any]]]:
        """Each team's `teams.flow_rows` for the Settings page's **flow** pick (§4.5a, §4.9c), a team
        whose repo this host cannot read having rows that judge nothing (`unread`). A node draws none:
        the org is the home's (§4.4a)."""
        if hosts.is_node():
            return {}
        here = host_name()
        with timing.step("flows"):  # each team's repo read for its flow's rows (TD-884)
            return {n: teams.flow_rows(org, t, t.host or here, here) for n, t in org.teams.items() if t.flows}

    @app.post("/api/settings/teams")
    async def settings_teams(request: Request):  # noqa: C901 — TD-3732
        """§4.5a *Settings page: Teams* → **Save** / **Clear**: `{team, until?, reserve?, balance?,
        schedule?}` — `until` in the CLI's forms (`06:00`, `+8h`, ISO) read in this host's clock and handed over as
        an instant, `null` to clear; `reserve` a whole percent, `0` or empty clearing it; `balance`
        (§6 *Balance*) the lines whole, `{prs?, oldest?, review?}`, or `null` for the switch off — a
        line left out is a line not drawn, and the agent's refusal names what is wrong; `schedule` (§6
        *Schedule*, TD-1346) the rule whole, `{start: reset, profile, window}`, or `null` for the switch off,
        checked by the agent as `ao schedule` is (a label the profile does not report is refused). A team the
        org does not define is refused, naming the defined ones, as `ao team until` refuses it."""
        body = await body_of(request)
        team = str(body.get("team") or "")
        defined = org_here()[0].teams
        # a switched team is held in `settings.yml` and in no `org.yml` (§4.9d *Before and after the cut-over*)
        held = {} if team in defined else (await call("settings")).get("switched_teams") or {}
        if team not in defined and team not in held:
            raise HTTPException(
                400, f"no team {team!r}: the org defines {', '.join(sorted(defined)) or 'none'} (design §4.9)"
            )
        change: dict[str, Any] = {}
        if "until" in body:
            when = str(body.get("until") or "").strip()
            try:
                change["until"] = clistop(when) if when else None
            except AgentError as e:
                raise HTTPException(400, str(e)) from None
        if "reserve" in body:
            r = str(body.get("reserve") if body.get("reserve") is not None else "").strip()
            if r and not r.isdigit():
                raise HTTPException(400, f"reserve priority is a whole percent, not {r!r}")
            change["reserve"] = int(r) if r and int(r) else None  # 0 clears it, as `ao team reserve 0` does
        if "balance" in body:
            bal = body.get("balance")
            if bal is not None and not isinstance(bal, dict):
                raise HTTPException(400, "balance is its lines, {prs, oldest, review}, or null for off")
            if bal is not None:
                bal = {k: v for k, v in bal.items() if not (v is None or v is False or v == "")}
                if re.fullmatch(r"[0-9]+", str(bal.get("prs", "")).strip()):
                    bal["prs"] = int(str(bal["prs"]).strip())  # a field's text; anything else the agent refuses
                if not bal:
                    raise HTTPException(
                        400,
                        "balance draws at least one line: open PRs, the oldest or the techlead's queue"
                        " — or turn it off",
                    )
            change["balance"] = bal
        if "schedule" in body:
            rule = body.get("schedule")
            if rule is not None and not isinstance(rule, dict):
                raise HTTPException(400, "schedule is {start: reset, profile or login, window}, or null for off")
            change["schedule"] = rule
        flow = str(body.get("flow") or "") if "flow" in body else None
        if not change and flow is None:
            raise HTTPException(400, "teams: send until, reserve, balance, schedule or flow")
        got: dict[str, Any] = {}
        org = org_here()[0]
        if flow is not None:  # **flow**: checked before anything is written, so a refusal saves nothing
            if hosts.is_node():
                raise HTTPException(409, node_org_note())
            try:
                await asyncio.to_thread(teamrun.check_pick, rpc, org, team, host_name(), flow)
            except (teams.TeamError, ValueError, OSError, AgentError, AgentUnavailable) as e:
                raise HTTPException(400, f"flow not set — {str(e).strip(chr(34))}") from None
        if change:
            got = await call("set_settings", teams={team: change})
            with contextlib.suppress(Exception):  # the header's stops note reads the new time on the next delta
                uiconf.set_read(await call("settings"))
        if flow is not None:  # …then written and nothing more (§4.9c, TD-356)
            try:
                picked = await asyncio.to_thread(teamrun.pick_flow, rpc, org, team, host_name(), flow)
            except (teams.TeamError, ValueError, OSError, AgentError, AgentUnavailable) as e:
                raise HTTPException(400, f"the rest saved; flow not set — {str(e).strip(chr(34))}") from None
            got = {**got, "pick": picked}
        return answer(got)

    @app.post("/api/settings/repos")
    async def settings_repos(request: Request):
        """§4.5a *Settings page: Repos* → the promote's **auto** switch, `{repo, auto: bool}`, written
        to `repos.<repo>.promote.auto`, or the **pull** switch, `{repo, pull: bool}`, written to
        `repos.<repo>.pull` (§6 *Pull*, TD-263), or the **sync** switch, `{repo, sync: bool}`, written to
        `repos.<repo>.sync.auto` (§6 *Sync*, TD-685), or the **Sweep** card's **swept** switch, `{repo, sweep:
        bool}`, written to `repos.<repo>.sweep` (§4.9b *The switch*, TD-1091) — each through `set_settings`,
        one key a press."""
        body = await body_of(request)
        repo, auto, pull, sync = str(body.get("repo") or ""), body.get("auto"), body.get("pull"), body.get("sync")
        keys = [k for k in ("auto", "pull", "sync", "sweep") if k in body]
        if not repo or len(keys) != 1 or not isinstance(body[keys[0]], bool):
            raise HTTPException(
                400,
                "repos: send {repo, auto: true|false}, {repo, pull: true|false}, {repo, sync: true|false} "
                "or {repo, sweep: true|false}",
            )
        if keys == ["sweep"]:
            return answer(await call("set_settings", repos={repo: {"sweep": body["sweep"]}}))
        if keys == ["pull"]:
            return answer(await call("set_settings", repos={repo: {"pull": pull}}))
        if keys == ["sync"]:
            return answer(await call("set_settings", repos={repo: {"sync": {"auto": sync}}}))
        return answer(await call("set_settings", repos={repo: {"promote": {"auto": auto}}}))

    @app.post("/api/settings/personal")
    async def settings_personal(request: Request):
        """§4.5a *Settings page: You, Personal repo* (§4.9f *The Personal repo*, TD-3640): `{repo}` (**Use a repo I
        have**), `{make, folder?}` (**Make one for me**) or `{clear: true}`, to `personal_set`, an operation where
        the page names one; a refusal is said in place in the RPC's words."""
        body = await body_of(request)
        keys = ("repo", "make", "folder", "clear")
        if not isinstance(body, dict) or not set(body) <= {*keys, "op", "wait", "was"}:
            raise HTTPException(400, "personal: send {repo}, {make, folder} or {clear: true}")
        got = await call("personal_set", **{k: body[k] for k in keys if k in body}, **_press_args(body))
        return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})

    @app.post("/api/settings/you")
    async def settings_you(request: Request):  # noqa: C901 — TD-3732
        """§4.5a *Settings page: You* → **Save**: `{open_in?, file_link?: {folder_first?, wait?}, terminal?: {size?,
        face?, copy_on_select?}, inbox?: {board_show?}, attach?: {max?}, composer?}` into `person:` through
        `set_settings`, which validates each and refuses a session. `open_in` is `vscode`, `none` or `{label, url,
        file}` (TD-536) — a template the UI would
        refuse (§5: its scheme) is refused here in the same words, before it is written; a `null` clears a key."""
        body = await body_of(request)
        change: dict[str, Any] = {}
        if "open_in" in body:
            o = body["open_in"]
            if o is not None:
                got = uiconf.parse_open_in(o)
                if got.error:
                    raise HTTPException(400, got.error)
            change["open_in"] = o
        fl = body.get("file_link")
        if fl is not None:  # **file link** (§4.5a, §5 `person.file_link`, TD-536); `set_settings` refuses a bad value
            if not isinstance(fl, dict) or not set(fl) <= {"folder_first", "wait"}:
                raise HTTPException(400, "you: file_link takes folder_first and wait")
            change["file_link"] = fl
        term = body.get("terminal")
        if term is not None:
            if not isinstance(term, dict) or not set(term) <= {"size", "face", "copy_on_select"}:
                raise HTTPException(400, "you: terminal takes size, face and copy_on_select")
            change["terminal"] = term
        inbox = body.get("inbox")
        if inbox is not None:  # **board items shown** (§4.5a, TD-220 slice 4); `set_settings` refuses a bad value
            if not isinstance(inbox, dict) or not set(inbox) <= {"board_show"}:
                raise HTTPException(400, "you: inbox takes board_show")
            change["inbox"] = inbox
        attach = body.get("attach")
        if attach is not None:  # **attachment bound** (§4.5 screen 8, TD-478); `set_settings` refuses a bad value
            if not isinstance(attach, dict) or not set(attach) <= {"max"}:
                raise HTTPException(400, "you: attach takes max")
            change["attach"] = attach
        if "answer_undo" in body:  # **undo an answer for** (§4.5a, TD-3496); `set_settings` refuses a bad value
            change["answer_undo"] = body["answer_undo"]
        if "composer" in body:  # **the bar** (§4.5a *Focus composer*, TD-500); `set_settings` refuses a bad value
            change["composer"] = body["composer"]
        if not change:
            raise HTTPException(400, "you: send open_in, file_link, terminal, inbox, attach, composer or answer_undo")
        return answer(await call("set_settings", person=change))

    @app.post("/api/settings/notify")
    async def settings_notify(request: Request):
        """§4.5a **You**: **Telegram** → **Save**: `{telegram: {on, secrets, link}}` into `notify:` through
        `set_settings` (§4.10, TD-319), an empty field cleared — whose refusal (`on` with no secrets, a
        secrets that is not a `project/config`, a link that is not `http(s)://`) is said in place."""
        body = await body_of(request)
        tg = body.get("telegram")
        if not isinstance(tg, dict) or not tg or not set(tg) <= {"on", "secrets", "link"}:
            raise HTTPException(400, "notify: send {telegram: {on, secrets, link}}")
        change = {k: (v.strip() or None) if isinstance(v, str) else v for k, v in tg.items()}
        return answer(await call("set_settings", notify={"telegram": change}))

    @app.post("/api/settings/notify_test")
    async def settings_notify_test(request: Request):
        """§4.5a **You**: **Telegram** → **Send a test**: `notify_test` (§4.10) — one message now with the
        saved values, whatever the switch says, sent from the home; its result in words. **Push**'s **Send a
        test to this device** sends `{channel: push, device}` (TD-1305)."""
        body = await body_of(request)
        if body.get("channel") == "push":
            return JSONResponse({"ok": True, **(await call("notify_test", channel="push", device=body.get("device")))})
        return JSONResponse({"ok": True, **(await call("notify_test"))})

    @app.post("/api/settings/push")
    async def settings_push(request: Request):
        """§4.5a **You**: **Push** → **Save** (TD-1305): `{on, telegram, secrets}` into `notify.push` through
        `set_settings`, an empty secrets cleared (sends then read Telegram's) — its refusal said in place."""
        body = await body_of(request)
        if not body or not set(body) <= {"on", "telegram", "secrets"}:
            raise HTTPException(400, "push: send {on, telegram, secrets}")
        change = {k: (v.strip() or None) if isinstance(v, str) else v for k, v in body.items()}
        return answer(await call("set_settings", notify={"push": change}))

    @app.post("/api/settings/push_subscribe")
    async def settings_push_subscribe(request: Request):
        """**tell me on this device** on (§4.5a **You**: **Push**, §4.10 *On and off, per device*): the browser's
        subscription to `push_subscribe {endpoint, keys, label, key}`, answering `{id}`; lands at once."""
        body = await body_of(request)
        params = {k: body.get(k) for k in ("endpoint", "keys", "label", "key", "replaces") if body.get(k) is not None}
        return JSONResponse({"ok": True, **(await call("push_subscribe", **params))})

    @app.post("/api/settings/push_unsubscribe")
    async def settings_push_unsubscribe(request: Request):
        """**tell me on this device** off, or a device's **Remove** (§4.5a **You**: **Push**): `push_unsubscribe
        {id}`; lands at once."""
        body = await body_of(request)
        return JSONResponse({"ok": True, **(await call("push_unsubscribe", id=body.get("id")))})

    @app.post("/api/settings/push_key")
    async def settings_push_key(request: Request):
        """**Make key** (§4.5a **You**: **Push**, §4.10 *The key*): `push_key` at the home, its result in
        words; the private key is never shown."""
        return JSONResponse({"ok": True, **(await call("push_key"))})


def _inbox_routes(app: FastAPI, h: SimpleNamespace) -> None:  # noqa: C901 — whole: it only registers this page's routes, and each of them is counted by itself
    """The person's Inbox: the page, its payload and its controls (design §4.10, §4.5a)."""
    call = h.call
    board_view = h.board_view

    ledger_view = h.ledger_view  # `Readings.ledger_view`: the Queue draws these rows on their cards (TD-771)

    async def notes_read() -> tuple[Mapping[str, Any], Mapping[str, Any], bool]:
        """What **Notes** is made from (§4.5d *Notes*): the Inbox's sections and the person inbox as read, from the
        kept Inbox part where there is one, else derived for this request, with whether the host agent is down."""
        if (kept := await h.inbox_kept()) is not None:
            return kept["sections"], kept["got"], kept["down"] is not None
        try:
            fleet = await call("list")
            part = await inbox_reading(h, fleet, await h.queue_cards())
        except HTTPException as e:
            if e.status_code != 503:
                raise
            return {}, {}, True
        return part["sections"], part["got"], False

    async def notes_data(params: Mapping[str, str]) -> dict[str, Any]:
        """The Notes page's sections, each its newest ten unless it is asked for whole: `all` names sections (`1`: every
        one), `find` reads them all, and `row` the one that holds its row."""
        secs, got, down = await notes_read()
        find = str(params.get("find") or "").strip()
        named = str(params.get("all") or "").split(",")
        key = needs_mod.row_key(str(params.get("row") or ""))
        standing = frozenset(str(e.get("id")) for e in got.get("entries") or ())
        drawn = notes_mod.sections(secs, standing)

        def make() -> dict[str, Any]:
            template = templates.get_template("notes_rows.html")
            out = []
            for name, title in notes_mod.SECTIONS:
                rows = drawn[name]
                at = next((i for i, e in enumerate(rows) if key and key in (queue_row_key(e)[0], e.get("key"))), None)
                whole = bool(find) or "1" in named or name in named or (at is not None and at >= notes_mod.TOP)
                sent = rows if whole else rows[: notes_mod.TOP]
                out.append(
                    {
                        "name": name,
                        "title": title,
                        "n": len(rows),
                        "more": len(rows) - len(sent),
                        "open": name not in notes_mod.SHUT or at is not None,
                        "dismiss": name in notes_mod.DISMISS_ALL and bool(rows),
                        "html": Markup(template.render(rows=sent, section=name, origin="")),
                    }
                )
            return {
                "sections": out,
                "find": find,
                "agent_down": down,
                "archived_week": int(secs.get("archived_week") or 0),
                "new": notes_mod.new_stamps(drawn),
            }

        return await timing.off(make)

    @app.get("/notes", response_class=HTMLResponse)
    async def notes_page(request: Request):
        """design §4.5d *Notes*, §4.5a **Notes page** (TD-3903): what needs nobody, in six sections."""
        repos_omit(REPOS_OMIT_INBOX)
        await h.read_who(request)
        data = await notes_data(request.query_params)
        down = data["agent_down"]
        usage, build = ({}, None) if down else await page_chips(call, h.kept_records())
        ctx = {
            **data,
            "host": host_name(),
            "active": "Notes",
            "volatile": hosts.local_host().volatile,
            "origin": page_origin(request),
            "board_choices": await asyncio.to_thread(board_choices),
            "usage": usage,
            "build_chip": build,
            **tab_counts((await notes_read())[0]),
        }
        return templates.TemplateResponse(request, "notes.html", ctx)

    @app.get("/api/notes/new")
    async def api_notes_new():
        """The stamps the Queue's ***Notes · n new*** counts (§4.5d *New*)."""
        repos_omit(REPOS_OMIT_INBOX)
        return JSONResponse({"new": notes_mod.new_stamps(notes_mod.sections((await notes_read())[0]))})

    @app.get("/api/notes")
    async def api_notes(request: Request):
        """The Notes page's re-read: each section's rows and numbers, and the stamps the Queue's link counts."""
        repos_omit(REPOS_OMIT_INBOX)
        data = await notes_data(request.query_params)
        data["sections"] = {s["name"]: {**s, "html": str(s["html"])} for s in data["sections"]}
        return JSONResponse(data)

    @app.get("/inbox", response_class=HTMLResponse)
    async def inbox_page(request: Request):
        """design §4.5 screen 6 / §4.5a **Inbox page** (TD-069 steps 1 and 2): full width, the
        person inbox and the sessions' states in three sections, and the count that means *what is
        waiting on a person*. From step 3 the due board items join **Needs you** too. `?row=<key>`, what a phone was
        sent before the rows moved, redirects to the Queue (§4.5d *The links move with the rows*, TD-3902)."""
        if row := request.query_params.get("row"):
            return RedirectResponse(f"/queue?row={quote(row, safe='')}", status_code=303)
        repos_omit(REPOS_OMIT_INBOX)
        agent_down, fleet = False, []
        picks = rail_picks(request.query_params)
        whole = inbox_boxes.page_whole(request.query_params)
        # the `inbox` revision before the rows, so a build that ends between moves the page's stream past it (TD-4769)
        rev = h.inbox_rev()
        # the kept Inbox part (§4.5 *The Inbox's own time*, TD-3262, TD-4769, TD-4817): the request keeps only its own
        # picks, and asks `whoami` and the top bar's chips while the rail is counted over them and the boxes are drawn,
        # off the loop
        if (kept := await h.inbox_kept()) is not None:
            down = kept["down"] is not None  # the note over the kept rows, as the page drew it from its own reads
            sections = kept["sections"]
            ctx = {
                "sections": sections,
                "picks": picks,
                "origin": page_origin(request),
                "board_note": kept["board_note"],
                "horizon": kept["hz"],
                "ledger": kept["lf"],
                "board_choices": kept["choices"],
                "host": host_name(),
                "active": "Inbox",
                "agent_down": down,
                "volatile": hosts.local_host().volatile,
                # a page drawn while its rows were loading, or with the host agent down, reads again at once
                "inbox_rev": None if down or kept["board_note"] == ROWS_LOADING_NOTE else rev,
            }
            director = not down and director_shown(kept["director"], sections)

            async def chips() -> tuple[dict[str, Any], dict[str, str] | None]:
                if down:
                    return {}, None
                with timing.step("chips"):
                    return await page_chips(call, h.kept_records())

            async def boxed() -> tuple[dict[str, Any], inbox_boxes.Boxes]:
                with timing.step("render"):  # the wait for the kept set and its making in it (TD-4820)
                    bx = await h.boxes(kept, ctx["origin"], whole)
                    return await boxes_drawn(ctx, kept["rail"], director, whole, bx)

            _, (usage, build), drawn = await asyncio.gather(h.read_who(request), chips(), boxed())
            ctx.update(usage=usage, build_chip=build)
            return await page_made(request, ctx, drawn, whole)
        await h.read_who(request)  # before anything a refusal could leave by: its page draws the banner
        choices = await asyncio.to_thread(board_choices)  # once for the request (§4.5 *Page loads*, TD-879)
        try:
            fleet = await call("list")  # the page's one list, kept for the usage chip (TD-287)
            got, states = await h.person_inbox(fleet, choices=choices), await h.person_states(fleet)
        except HTTPException as e:
            if e.status_code != 503:
                raise
            got, states, agent_down = {"entries": []}, [], True  # the banner + Retry, never a bare 503
        # the Queue's reading first: the kept rows read after it are at or past it (TD-3217)
        cards = {} if agent_down else await h.queue_cards()
        # with the host agent down nothing is claimed as waiting — the Org's top bar and the poll say
        # the same — so the board is left unread rather than counted on this page alone (review of #472)
        hz, board_note = (
            ({"due": [], "ahead": [], "hidden": [], "waiting": [], "snoozed": [], "line": None}, "")
            if agent_down
            else await board_view(choices)
        )
        # the ledger first: what a board line covers is read through its open entries (TD-1380)
        lf = {"n": 0, "groups": []} if agent_down else await ledger_view(fleet, got["entries"], got.get("handed") or ())
        roots = {} if agent_down else await h.repo_roots()
        has_director = not agent_down and await director_defined(h)  # the rail's Director line (TD-1935)
        # the route's own work after its reads, named (§4.5 *The Inbox's own time*, TD-3261)
        with timing.step("sections"):
            hz = with_standings(hz, fleet)
            sections = inbox_sections(
                got["entries"],
                states=states,
                trail=got.get("trail") or (),
                attention_snoozed=got.get("attention_snoozed"),
                stops=got.get("stops"),
                handed=got.get("handed") or (),
                # due rows, and the answered ones that wait on a session (TD-305), with the fleet for
                # the *waiting on …* words
                boards=hz["due"] + hz["waiting"],
                snoozed=hz["snoozed"],
                fleet=fleet,
                cards=cards,
                roots=roots,
                entries_open=lf.get("entries"),
                recommended=lf.get("recommended") or (),
                archived_week=got.get("archived_week") or 0,
            )
            # the ledger's rows and the board's lines not yet due whose entry a Queue card holds are drawn there
            # (§4.5 screen 6 *Where a row is drawn*, TD-771): *Later* keeps the rest
            lf, ahead, _, unshown = split_later(
                lf, hz["ahead"], cards, hz["hidden"], hz["due"], lf.get("entries"), hz["waiting"]
            )
            hz = horizon_left(hz, ahead, unshown)
            rows = rail_rows(sections, hz["ahead"], ledger_rows(lf))
        ctx = {
            "sections": sections,
            "picks": picks,
            "origin": page_origin(request),
            "board_note": board_note,
            "horizon": hz,
            "ledger": lf,
            "board_choices": choices,
            "host": host_name(),
            "active": "Inbox",
            "agent_down": agent_down,
            "volatile": hosts.local_host().volatile,
            "usage": {} if agent_down else await chip_usage(call, fleet),
            "build_chip": None if agent_down else await chip_build(call),
            "inbox_rev": None,  # derived, not of a kept revision: the page reads at once (TD-4769)
        }
        director = director_shown(has_director, sections)
        with timing.step("render"):
            drawn = await boxes_drawn(ctx, rows, director, whole)
        return await page_made(request, ctx, drawn, whole)

    async def boxes_drawn(
        ctx: Mapping[str, Any],
        rows: list[dict[str, str]],
        director: bool,
        whole: frozenset[str],
        bx: inbox_boxes.Boxes | None = None,
    ) -> tuple[dict[str, Any], inbox_boxes.Boxes]:
        """The rail counted over `rows` and, where no kept set is handed in (`bx`), every box drawn, on a worker
        thread. The caller counts it under `render`, the wait for the thread and the loop in it (§4.5 *The Inbox's own
        time*, TD-4817)."""
        return await timing.off(draw_boxes, ctx, rows, director, whole, bx)

    def draw_boxes(
        ctx: Mapping[str, Any],
        rows: list[dict[str, str]],
        director: bool,
        whole: frozenset[str],
        bx: inbox_boxes.Boxes | None,
    ) -> tuple[dict[str, Any], inbox_boxes.Boxes]:
        with timing.step("rail"):
            rail = rail_counts(rows, ctx["picks"], director)
        if bx is None:
            unpicked = rail_counts(rows, rail_picks({}), director)
            bx = inbox_boxes.draw(ctx["sections"], ctx["horizon"], ctx["ledger"], unpicked, ctx["origin"], whole)
        return rail, bx

    async def page_made(
        request: Request,
        ctx: dict[str, Any],
        drawn: tuple[dict[str, Any], inbox_boxes.Boxes],
        whole: frozenset[str],
    ) -> Response:
        """The Inbox page around its rail and boxes (`boxes_drawn`), on a worker thread, `render` as there."""
        rail, bx = drawn

        def make() -> Response:
            more = {**ctx, "rail": rail, "bx": bx, "whole": ",".join(sorted(whole)), **tab_counts(ctx["sections"])}
            return templates.TemplateResponse(request, "inbox.html", more)

        with timing.step("render"):
            return await timing.off(make)

    @app.get("/api/fold", response_class=HTMLResponse)
    async def api_fold(request: Request, key: str = ""):
        """design §4.5 *Page loads* (*A row's folded details on a Queue card*, TD-891): one fold's body, read
        on its first open, by the row renderer's own macro — the one source its key names: a board line
        (`board:<root>:<line>`, or `cb:board:…` for its *context* on a card) from the home's board reading, a
        ledger row (`ledger:<repo>:<id>`) from its repo's ledger reading, a mail item's *context* on a card
        (`card:<id>`, TD-911), else a person-inbox entry or a row handed to a seat by its id, a person's read marking
        nothing. A key that names nothing is a 404, which the fold says as *gone — reload*."""
        e: Any = None
        repos_omit(REPOS_OMIT_INBOX)
        if key.startswith(("board:", "cb:board:")):
            # a board line's details, or its *context* drawn whole on a card (`cb:board:…`, TD-1066)
            kind, bid = ("boardcard", key.removeprefix("cb:")) if key.startswith("cb:") else ("board", key)
            e = next((r for r in (await h.board_all())[0] if r.get("id") == bid), None)
            await h.repo_roots()  # the forge table its references are read against (TD-2428)
        elif key.startswith("ledger:"):
            kind = "ledger"
            rows = (r for g in (await h.ledger_view(None)).get("groups") or () for r in g.get("rows") or ())
            e = next((r for r in rows if r.get("row_id") == key), None)
            await h.repo_roots()
        elif key:
            # a mail item drawn whole on a card folds its *context* (`card:<id>`, §4.5 screen 12 *An item's shape*)
            kind, mid = ("card", key.removeprefix("card:")) if key.startswith("card:") else ("mail", key)

            async def records() -> list[dict[str, Any]]:
                with contextlib.suppress(HTTPException):
                    return await h.mail_records()
                return []

            # asked at once, none waiting on another (§4.5 *Page loads*, TD-3917); the one entry drawn (TD-3962)
            got, fleet, roots = await asyncio.gather(call("inbox", id=PERSON, only=mid), records(), h.repo_roots())
            # a row the person handed to a seat is the seat's entry, carried as `handed` (§4.10 *A look*)
            e = next((x for x in [*(got.get("entries") or ()), *(got.get("handed") or ())] if x.get("id") == mid), None)
            if e is not None:
                text_repos([e], fleet, roots)
            if e is not None and (e.get("passed_up") or e.get("routed")):
                # its *context* names the asker and the passer by the names they are known by, as the card does
                names = {o.get("id"): o.get("name") or o.get("id") for o in fleet}
                orphan = e.get("orphaned") if isinstance(e.get("orphaned"), dict) else {}
                e["from_name"] = str(orphan.get("name") or names.get(e.get("from"), e.get("from")))
                rec = e.get("recommend")
                if isinstance(rec, dict) and rec.get("by"):
                    e["passer_name"] = names.get(str(rec["by"]), str(rec["by"]))
                    e["passer_names"] = _passer_names(e, names)
        if e is None:
            raise HTTPException(404, f"{key or 'no key'}: gone — reload")
        with timing.step("render"):
            html = templates.get_template("fold_body.html").render(kind=kind, e=e, origin=page_origin(request))
        return HTMLResponse(html)

    def read_only_entry(
        e: dict[str, Any], th: Mapping[str, Any], names: Mapping, records: Mapping, now: datetime
    ) -> dict:
        """The head of an entry no row holds: *<sender> → <addressee>*, its pull request's link, and its close."""

        def known(sid: Any) -> str:
            return "you" if sid == "person" else str(names.get(sid) or sid)

        e["from_name"] = known(e.get("from"))
        e["to_name"] = ", ".join(known(x) for x in th.get("to") or ())
        if isinstance(e.get("pr"), int):
            sender = records.get(e.get("from")) or {}
            e["pr_url"] = reviewmod.pr_url(sender.get("repo") or sender.get("dir"), e["pr"])
        # `closed_by` is the answering reply's id, and no message id is written for the person: name its sender
        reply = next((t for t in th.get("entries") or () if t.get("id") == e.get("closed_by")), None)
        e["close_words"] = mail.closed_words(e, sent=True, replier=known(reply.get("from")) if reply else "")
        if e["close_words"]:
            e["close_age"] = _age(e.get("closed_at") or e.get("expired_at"), now)
        return e

    def read_only_line(th: Mapping[str, Any]) -> str:
        """The first of §4.5 screen 6 *The message page*'s lines that fits an entry no row of the page holds."""
        e = th["entry"]
        if e.get("from") == "person":
            return "from you — nothing to answer here"
        if th.get("held_by") == "person":  # the outcome note, which `inbox_sections` puts in no section
            return "addressed to you — listed under the question it reports on; nothing to answer here"
        if th.get("held_by") == "archive":
            at = instant(e.get("archived_at"))
            since = f" since {at.astimezone().date().isoformat()}" if at else ""
            return f"addressed to you — in the archive{since}; nothing to answer here"
        if "person" in (th.get("to") or ()):
            return "addressed to you — no longer in your inbox; nothing to answer here"
        return "between sessions — not addressed to you, nothing to answer here"

    @app.get("/message/{mid}", response_class=HTMLResponse)
    @app.get("/inbox/{mid}", response_class=HTMLResponse)
    async def inbox_entry_page(request: Request, mid: str):  # noqa: C901 — TD-3732
        """design §4.5 screen 6 *The message page*, §4.5a **Inbox message page** (TD-129, built by
        TD-136): one mail entry whole — its row, drawn by the row's own macro in the section the
        list has it in, so its controls, RPCs and confirms are the list's, with *details* open —
        then its thread from the person-only `thread` read, oldest first, none of it a control.
        **Back** returns to the list the page was opened from (`back`, the list's query) at this
        row. An entry no row of the page holds is drawn read-only from the copy `thread` found, with
        the line that says why nothing is to answer (TD-2430); one the home holds nowhere reads
        *gone*; a refusal (another host's id, §4.4a) reads in the host agent's words. Reading marks
        nothing (§4.10)."""
        repos_omit(REPOS_OMIT_INBOX)
        back = str(request.query_params.get("back") or "")
        # Back returns to the list the row is drawn in (§4.5 screen 6 *Where a row is drawn*, TD-771): the
        # Inbox's picks (`?…`), or the Queue's page with its picks (`/queue…`) for a row drawn on a card
        on_queue = back == "/queue" or back.startswith("/queue?")
        # …or a card's page (TD-1762): its path alone, used as is, and Back rings the item there (`item=`), no
        # fragment (§4.5 screen 12 *The card's page*)
        on_card = bool(re.fullmatch(r"/card/[^/?#\\\s]+", back))
        # …or the Notes page (§4.5d *The message page*, TD-3903): Back marks the row there
        on_notes = back == "/notes" or back.startswith("/notes?")
        back = back if back.startswith("?") or on_queue or on_card or on_notes else ""
        # a message no card of the Queue holds has no place to land on: `held=0` (TD-2429)
        fragment = "" if request.query_params.get("held") == "0" else f"#{mid}"
        ctx: dict[str, Any] = {
            "host": host_name(),
            "active": "Inbox",
            "usage": await chip_usage(call),
            "build_chip": await chip_build(call),
            "volatile": hosts.local_host().volatile,
            "mid": mid,
            "back_url": f"{back}{'&' if '?' in back else '?'}{urlencode({'row': mid})}"
            if on_notes
            else f"{back}?{urlencode({'item': mid})}"
            if on_card
            else f"{back}{fragment}"
            if on_queue
            else f"/inbox{back}#{mid}",
            "origin": page_origin(request),
            "fold_open": True,
            "entry": None,
            "section": "",
            "thread": [],
            "pruned": False,
            "gone": "",
            "readonly": "",  # the line under an entry no row holds, which has no answer part
        }
        unreachable = f"{host_name()}: host agent unreachable — no mail can be read until it is back"

        def find(sections: Mapping[str, Any]) -> None:
            for sec in INBOX_SECTIONS:
                e = next((x for x in sections[sec] if x.get("id") == mid and not x.get("row")), None)
                if e is not None:
                    ctx["entry"], ctx["section"] = e, sec
                    return

        # its entry and its section from the kept Inbox part (TD-3262); one the part does not hold yet — after the
        # last build, opened from a fresh link or a Telegram note — is derived for this request, as before
        # the `inbox` revision before the kept part is read, so the page's stream sees a build that ends before it joins
        # (review of #6262): drawn at or behind the rows it draws, never past them
        ctx["inbox_rev"] = h.inbox_rev()
        kept = await h.inbox_kept()
        # the boards **Put on the board** offers: the build's (TD-4817), else read off the loop
        choices = kept["choices"] if kept is not None else await asyncio.to_thread(board_choices)
        ctx["board_choices"] = choices
        # a reload after its own press, which sent the serial: whether its rows were built after it (TD-3262)
        ctx["rows_after"] = (_ROWS_DEADLINE.get() or {}).get("after")
        fleet: list[dict[str, Any]] | None = None
        if kept is not None and kept["down"] is not None:
            ctx["gone"] = unreachable
            return templates.TemplateResponse(request, "inbox_entry.html", ctx)
        if kept is not None:
            got = kept["got"]
            find(kept["sections"])
        if ctx["entry"] is None:
            try:
                fleet = await call("list")  # one read, for the states, the mail's names and its repos
                got, states = await h.person_inbox(fleet, choices=choices), await h.person_states(fleet)
            except HTTPException as e:
                if e.status_code != 503:
                    raise
                ctx["gone"] = unreachable
                return templates.TemplateResponse(request, "inbox_entry.html", ctx)
            find(
                inbox_sections(
                    got["entries"],
                    states=states,
                    trail=got.get("trail") or (),
                    attention_snoozed=got.get("attention_snoozed"),
                    stops=got.get("stops"),
                    handed=got.get("handed") or (),
                    fleet=fleet,
                    roots=await h.repo_roots(),
                )
            )
        th = None
        if ctx["entry"] is None:
            # no row holds it: the copy `thread` finds, read-only (§4.5 screen 6 *An entry no row of the page holds*)
            gone = f"gone — nothing holds {mid}: it was dismissed or pruned, or the id is mistyped"
            try:
                th = await call("thread", msg=mid)
            except HTTPException as err:
                if err.status_code == 503:
                    ctx["gone"] = unreachable
                else:  # an `@<host>` id (§4.4a) is refused in the host agent's own words
                    words = str(err.detail)
                    ctx["gone"] = gone if "nothing holds" in words else words
                return templates.TemplateResponse(request, "inbox_entry.html", ctx)
            if not th.get("entry"):  # an `@<host>` id the person inbox holds, or an older host agent's reply
                ctx["gone"] = gone
                return templates.TemplateResponse(request, "inbox_entry.html", ctx)
        elif ctx["entry"].get("handed_row"):
            # a handed entry's one copy is its holder's, and its thread here is the person inbox's
            # entries on its root — the seat's questions and the person's answers to them (§4.10 *An
            # entry handed to a seat*)
            # copies: `text_repos` below stamps them, and the kept part is never written (TD-4769)
            th = {"entries": [dict(e) for e in got["entries"] if e.get("root") == mid], "pruned": False}
        else:
            try:
                th = await call("thread", msg=mid)
            except HTTPException as err:
                # an older host agent has no `thread`: the entry still reads whole, the thread says why
                ctx["thread_error"] = str(err.detail)
                th = {"entries": [], "pruned": False}
        # a thread reaches senders the person inbox never heard from (a techlead's reply to its asker)
        fleet = await call("list") if fleet is None else fleet
        # a row's entry's repo is stamped already (the kept part, or `inbox_sections` above); the thread's, and a
        # read-only copy's, here (TD-2428)
        read_only = ctx["entry"] is None
        copies = [th["entry"]] if read_only else []
        text_repos([*(th.get("entries") or ()), *copies], fleet, await h.repo_roots())
        names = {o.get("id"): o.get("name") or o.get("id") for o in fleet}
        records = {o.get("id"): o for o in fleet}
        now = datetime.now(UTC)

        def drawn(t: Mapping[str, Any]) -> dict[str, Any]:
            sender = records.get(t.get("from")) or {}
            return {
                **t,
                "from_name": "person" if t.get("from") == "person" else names.get(t.get("from")) or t.get("from"),
                "from_open": t.get("from") if t.get("from") in names else "",  # its paths' context (TD-1108)
                "from_cwd": str(sender.get("cwd") or ""),  # …and its asker's key (§4.6, TD-1988)
                "age": _age(t.get("at"), now),
            }

        # a row of *Alerts* or *Also for you* opened with no list behind it, as from a phone, goes back to it there
        # (§4.5d *The links move with the rows*)
        if not back and (ctx["entry"] or {}).get("home") in (needs_mod.CARD, needs_mod.ALERTS, needs_mod.ALSO):
            ctx["back_url"] = f"/queue?row={quote(mid, safe='')}"
        if read_only:
            ctx["entry"] = read_only_entry(drawn(th["entry"]), th, names, records, now)
            ctx["readonly"] = read_only_line(th)
        ctx["thread"] = [drawn(t) for t in th.get("entries") or () if t.get("id") != mid]
        ctx["pruned"] = bool(th.get("pruned"))
        return templates.TemplateResponse(request, "inbox_entry.html", ctx)

    @app.get("/api/person/inbox")
    async def api_person_inbox(request: Request):
        """design §4.5a Sessions top bar **Inbox** and the **Inbox page** (§4.10): the entries, which
        section each is in, their rendered rows, and `needs` — the count, computed in the one place
        (`inbox_sections`) the page renders from, so the top bar's number and the page cannot
        disagree. Both poll this: the pushed stream carries session records only, and the person
        inbox belongs to none. The read marks nothing (`person_inbox`, above).

        From TD-069 step 2 the **state rows** ride this poll too, rendered from a fresh `list`
        (`person_states`): the Org's pushed stream is per-record and this page is per-person, so
        the simplest correct thing is one snapshot per poll — a row whose state changed in between
        is corrected by the next one, and a permission answered here leaves at once because the
        press refreshes.

        A reader that holds boxes sends `have=` (§4.5 *The Inbox's own time*, TD-4769): it is answered without
        `entries`, without the markup of each box whose digest it named, with the two long lists cut to their newest
        ten but those `all=` names, and with the rail's numbers. One that sends no `have` is answered whole.

        `?counts=1` is the top bar's read on every other page (TD-611): the same `inbox_sections`,
        so the numbers are the page's, but nothing rendered and no entries sent — the full read is
        megabytes of markup on the UI's one loop, which every Focus keystroke shares."""
        repos_omit(REPOS_OMIT_INBOX)
        watching = request.query_params.get("watching") == "1"  # the page is visible (§4.10, TD-319)
        if request.query_params.get("counts") == "1":
            # the keeper's numbers, counted fresh for this page's `watching`; `since=<rev>` it already
            # holds answers `{unchanged: true}` (§4.4 *The Inbox's counts*, TD-616)
            gz = gzip_ok(request)
            return json_answer(json_body(await h.counts.read(watching, request.query_params.get("since")), gz), gz)
        origin, gz = page_origin(request), gzip_ok(request)
        sent = request.query_params.get("have")
        have = None if sent is None else inbox_boxes.held_digests(sent)
        asked = inbox_boxes.asked_whole(request.query_params.get("all"))
        whole = frozenset(inbox_boxes.LONG) if have is None else asked
        # the kept Inbox part (§4.5 *The Inbox's own time* item 2, TD-3262): its rows from memory; a visible page's
        # poll still makes the person inbox's read with `watching`, whose answer is set aside — the server cannot tell
        # a poll whose page has a stream from one whose page has none, and the read is cheap
        if (kept := await h.inbox_kept()) is not None:
            if watching:
                await h.looking()
            down = kept["down"]
            build = None if down else await chip_build(call)
            bx = None
            if have is not None:  # a reader that holds boxes takes the kept ones (TD-4820)
                with timing.step("render"):
                    bx = await h.boxes(kept, origin, whole)
            needs, body = await asyncio.to_thread(
                poll_body,
                kept["got"],
                kept["sections"],
                kept["hz"],
                kept["lf"],
                kept["board_note"],
                kept["rail"],
                kept["director"],
                build,
                origin,
                gz,
                down,
                have,
                whole,
                bx,
            )
            if down is None:
                h.needs_cache["rows"] = needs  # the next delta's *asked you* lines on the Org (TD-354)
            return json_answer(body, gz)
        try:
            fleet = await call("list")  # the page's one list, kept for the board's *waiting on* (TD-305)
            choices = board_choices()  # once for the request (§4.5 *Page loads*, TD-879)
            got, states = await h.person_inbox(fleet, watching=watching, choices=choices), await h.person_states(fleet)
        except HTTPException as e:
            if e.status_code != 503:
                raise
            # The page's own load already answers a host agent that is down with a banner; its
            # **poll** answered a bare 503, which the client could only drop on the floor — the
            # rows would sit there looking current (design §4.5 *there is no silent failure path*,
            # TD-069's leftover). So the poll says it in a shape the page can render: no entries,
            # no counts claimed, and the reason in words — on a `counts` read too, whose
            # `agent_down` and `why` are the same here and the rest is empty.
            return {
                "entries": [],
                "sections": {k: [] for k in INBOX_SECTIONS},
                "needs": None,  # not zero: nothing is *known* to be waiting, which is not *nothing is*
                "fyi_n": None,  # the same rule for the second number: not known is not zero
                "overdue_n": None,  # …and the rollup's overdue count (TD-178)
                "snoozed_n": 0,
                "answered_marks": None,  # not known either: the team headers keep what they showed
                "html": {},
                "unread": None,
                "agent_down": True,
                "why": str(e.detail),
            }
        # the Queue's reading first: the kept rows read after it are at or past it (TD-3217)
        cards, roots = await h.queue_cards(), await h.repo_roots()
        hz, board_note = await board_view(choices)
        build = await chip_build(call)
        lf = await ledger_view(fleet, got["entries"], got.get("handed") or ())
        has_director = await director_defined(h)  # the rail's Director line (§4.9b *The Director filter*, TD-1935)
        opened = lf.get("entries")  # what a board line covers is read through them (TD-1380)
        with timing.step("sections"):  # the poll's own work, named (§4.5 *The Inbox's own time*, TD-3261)
            hz = with_standings(hz, fleet)
            lf, ahead, _, unshown = split_later(
                lf, hz["ahead"], cards, hz["hidden"], hz["due"], opened, hz["waiting"]
            )  # a card's is drawn there (TD-771)
            hz = horizon_left(hz, ahead, unshown)

        def read() -> tuple[list[dict[str, Any]], bytes]:
            """Everything after the awaits, on a worker thread (TD-611 slice 2): the sections, the
            markup and the JSON were half a second of the UI's one loop per full read, which every
            Focus keystroke and output frame shares. The body is encoded here, and gzipped here when
            the browser takes it, so nothing the size of the inbox is touched on the loop. The derivation is
            the request's `sections` (TD-3261), its markup `render` and the rail's `rail` (TD-3262)."""
            with timing.step("sections"):
                sections = inbox_sections(
                    got["entries"],
                    states=states,
                    trail=got.get("trail") or (),
                    attention_snoozed=got.get("attention_snoozed"),
                    stops=got.get("stops"),
                    handed=got.get("handed") or (),
                    boards=hz["due"] + hz["waiting"],
                    snoozed=hz["snoozed"],
                    fleet=fleet,
                    cards=cards,
                    roots=roots,
                    entries_open=opened,
                    recommended=lf.get("recommended") or (),
                    archived_week=got.get("archived_week") or 0,
                )
                rows = rail_rows(sections, hz["ahead"], ledger_rows(lf))
            return poll_body(
                got, sections, hz, lf, board_note, rows, has_director, build, origin, gz, None, have, whole
            )

        needs, body = await asyncio.to_thread(read)
        h.needs_cache["rows"] = needs  # the next delta's *asked you* lines on the Org (TD-354)
        return json_answer(body, gz)

    def poll_body(
        got: dict[str, Any],
        sections: dict[str, Any],
        hz: dict[str, Any],
        lf: dict[str, Any],
        board_note: str,
        rows: list[dict[str, str]],
        has_director: bool,
        build: Any,
        origin: str,
        gz: bool,
        down: str | None = None,
        have: Mapping[str, str] | None = None,
        whole: Collection[str] = inbox_boxes.LONG,
        bx: inbox_boxes.Boxes | None = None,
    ) -> tuple[list[dict[str, Any]], bytes]:
        """The Inbox poll's answer (`/api/person/inbox`), on a worker thread: the entries, which section each is in,
        the numbers and every section's markup, encoded and gzipped here. `down` (the kept reading's mark, TD-3262)
        answers `agent_down` with no number claimed, beside the kept rows. `got` may be the kept part's, so it is
        copied before it is written. `rows` are the rail's (`rail_rows`): the kept part's, or the request's own where it
        derived. `bx` is the kept boxes where they stand (TD-4820), else they are drawn here."""
        got = dict(got)
        got["board_note"] = board_note
        got["rows_loading"] = board_note == ROWS_LOADING_NOTE  # the page reads again while it says so (TD-3217)
        got["sections"] = {k: [e["id"] for e in sections[k]] for k in INBOX_SECTIONS}
        got.update(counts_of(sections, build))
        # the rail's lines (§4.5 screen 6 *The rail*): a team or a repo appears or goes with its rows, so the poll
        # brings the groups' markup as it brings the rows'; the script presses the lines the URL picks
        with timing.step("rail"):
            rail = rail_counts(rows, rail_picks({}), director_shown(has_director, sections))
        if bx is None:
            with timing.step("render"):
                bx = inbox_boxes.draw(sections, hz, lf, rail, origin, whole, digests=have is not None)
        got["html"] = bx.html if have is None else {k: v for k, v in bx.html.items() if have.get(k) != bx.have[k]}
        if have is not None:
            got.pop("entries", None)  # the page reads none
            got.update(have=bx.have, more=bx.more, rail=rail)
        if down is not None:  # the host agent does not answer: nothing is claimed as waiting (§4.5, TD-3262)
            got.update(
                needs=None,
                fyi_n=None,
                overdue_n=None,
                answered_marks=None,
                unread=None,
                agent_down=True,
                why=f"host agent unreachable since {down}",
            )
        return sections["needs"], json_body(got, gz)

    # design §4.5a **Inbox row** controls (§4.10): each is a person's own act on their own inbox,
    # so each calls its RPC **caller-less** — a person is not a session, and every one of these is
    # refused to every session by the agent. The UI adds no rule of its own: a refusal comes back
    # as the toast every other RPC error on the page does.
    PERSON_ACTS = {
        "pause": "inbox_pause",
        "resume": "inbox_resume",
        "gowithit": "inbox_go_with_it",
        "notclear": "inbox_not_clear",  # **Not clear** (§4.10 rule 6, TD-1853): back to its writer, then counted
    }

    @app.post("/api/settings/person")
    async def api_settings_person(request: Request):
        """A person's own settings from a page (design §5 `person:`, §4.4a *Settings, replicated*):
        the Focus pane's **copy on select** toggle (§4.5a, TD-174), `{terminal: {copy_on_select}}`, and
        the grid a new session is pinned at (§4.6, TD-1919), `{terminal: {grid: [cols, rows]}}`, each
        through `set_settings`, which validates it and refuses a session. The page's next settings
        read takes it up, so the choice survives a reload."""
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        term = body.get("terminal") if isinstance(body, dict) else None
        if not isinstance(term, dict) or len(term) != 1:
            raise HTTPException(400, PERSON_TERMINAL_SEND)
        if "copy_on_select" in term:
            if not isinstance(term["copy_on_select"], bool):
                raise HTTPException(400, "person: send {terminal: {copy_on_select: true|false}}")
        elif "grid" in term:
            try:
                settings_mod.parse_terminal_grid(term["grid"])
            except ValueError as e:
                raise HTTPException(400, f"person: {e}") from None
        else:
            raise HTTPException(400, PERSON_TERMINAL_SEND)
        got = await call("set_settings", person={"terminal": term})
        h.settings_at["at"] = 0.0  # read it again before the next page is drawn
        h.counts.stir()  # the counts move with the person's settings (TD-616)
        return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})

    async def hand_of(body: Mapping[str, Any]) -> dict[str, Any]:
        """A live look's **Not right** hands its entry on in the same press (§4.5 screen 12 *After an answer*, *What
        follows an answer*; TD-3496): the page sends `hand: {repo, head}`, and this adds the repo's teams; it names no
        team, so the home chooses (§4.9b *A handed entry*). Where the teams cannot be read, the reason in their
        place."""
        sent = body.get("hand")
        if not isinstance(sent, dict):
            return {}
        try:
            plan = await h.entry_plan(str(sent.get("repo") or ""), "debt")
        except HTTPException as e:
            return {"hand": {"error": str(e.detail)}}
        return {
            "hand": {
                "head": str(sent.get("head") or ""),
                "type": plan["type"],
                "teams": [{"team": t["team"], "seat": t["seat"], "name": t["name"]} for t in plan["teams"]],
            }
        }

    @app.post("/api/person/{action}")
    async def api_person_action(action: str, request: Request):  # noqa: C901 — TD-3731
        """design §4.5a Sessions top bar **person inbox** → Reply and delete (§4.10): a person's reply
        lands in the sender's inbox (the agent addresses it to the entry's sender and closes its
        `ask`); delete removes the entry from the person inbox only — the sender keeps its copy.
        From 2026-09-19 (TD-069 step 1) the Inbox page's own controls join it: **Snooze** and
        a snoozed row's *now* (`inbox_snooze`, with and without an `until`), **Pause** / **Resume**, and
        **Go with it**."""
        if action not in PERSON_ACTIONS:  # each action named, so every press is in `HOLDS`, `NO_WAIT` or `WAITS`
            raise HTTPException(404, f"no action {action}")
        body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
        _log_sends(body)
        if action in PERSON_ACTS or action == "snooze":
            ref = str(body.get("msg") or "").strip()
            if not ref:
                raise HTTPException(400, f"{action} needs the entry's id")
            if action == "snooze":
                # no `until` is the clear — *now* on a snoozed row's Snooze menu (§4.10 *Snooze*, TD-373)
                until = str(body.get("until") or "").strip() or None
                got = await call("inbox_snooze", msg=ref, until=until)
            else:
                # an orphaned steer's Go with it is a press as an operation (§4.4, TD-3242): `op`, `wait` and `was`
                more = _press_args(body) if action in ("gowithit", "notclear") else {}
                if action == "notclear":  # the count (§4.10 rule 6), `<kind> <repo>:<ref> <writer>`, the home's to
                    # record as the press lands, once for its `id` (§4.4 *A press sent twice*, TD-3496)
                    target = f"{{kind}} {{repo}}:{ref} {{writer}}"
                    more["witness"] = {"word": "not-clear", "target": target}
                got = await call(PERSON_ACTS[action], msg=ref, **more)
            return JSONResponse({"ok": True, **got})
        if action == "hand_look":
            # design §4.5a **Send to reviewer** (§4.10 *A look*, TD-292 slice 4b): one press, no
            # dialog — `inbox_hand {msg, seat}`, the seat being the sender's team's techlead as this
            # page reads it from `org.yml`, since the RPC, `sessionorc`'s own code, reads none. No seat is passed as
            # "", and the agent's refusal says so in its own words, as it does a look already answered
            ref, team = str(body.get("msg") or "").strip(), str(body.get("team") or "").strip()
            if not ref:
                raise HTTPException(400, "Send to reviewer needs the look's id")
            org = await h.defs()
            t = org.teams.get(team)
            here = host_name()
            # a switched team names no techlead in `org.yml`: its built-in one, from the records (TD-2562)
            fleet = [] if t is not None and t.techlead is not None else await call("list")
            seat = look_seat(org, team, fleet, here)[0]
            got = await call("inbox_hand", msg=ref, seat=seat)
            return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})
        if action == "board":
            # design §4.5a **Due strip / Inbox board row** → **Snooze ▾** and **Done** on a board row
            # (§4.4 *Board write-back*, TD-069 step 3): the host agent edits the one line on origin's
            # head and lands it there by its own PR (TD-264). The row hands back what the reader gave it — the board,
            # the line and its text — and the agent refuses the edit when that line has moved on.
            what = str(body.get("action") or "")
            if what == "reply":
                # §4.5a *Due strip / Inbox board row* → **Reply** (§4.4, TD-142): the person's words
                # appended to the item's own line by `board_reply`, which re-checks the line as an
                # edit does; `refs` are the reader's when it carries them (TD-142 slice 2)
                board, text = str(body.get("board") or ""), str(body.get("text") or "")
                reply = str(body.get("reply") or "").strip()
                line = _row_line(body)
                if not board or not text or not reply:
                    raise HTTPException(400, "a board reply names the board, the item's text and the reply")
                refs = [str(r) for r in body.get("refs") or () if str(r).strip()]
                # §4.4 *A board line's id* (TD-603): the row's id, by which the agent finds the line first
                key = str(body.get("key") or "").strip()
                got = await call(
                    "board_reply",
                    board=board,
                    line=line,
                    text=text,
                    reply=reply,
                    refs=refs,
                    key=key,
                    **_press_args(body),
                    **await hand_of(body),
                )
                return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})
            if what == "add":
                # §4.5a *Inbox row: FYI* → **Put on the board** (TD-140): the form's board, text and
                # Due, and the entry it comes from; the agent writes the one line, commits it, and
                # only then dismisses the entry — its refusal is the form's, drawn in place
                ref, board, text = (str(body.get(k) or "").strip() for k in ("msg", "board", "text"))
                due = str(body.get("due") or "").strip()
                if not ref or not board or not text or not due:
                    raise HTTPException(400, "Put on the board names the entry, the board, the text and a Due date")
                got = await call(
                    "board_edit", board=board, action="add", text=text, due=due, entry=ref, **_press_args(body)
                )
                return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})
            if what not in BOARD_ACTS:
                raise HTTPException(400, f"a board row's act is {', '.join(BOARD_ACTS)}, not {what!r}")
            if what == "hand":
                # **Have a session do it** on a line naming its `Doer:` (§4.5 screen 12, TD-1660): straight to
                # the doer's techlead seat, the line closed Done naming the ask; else TD-1624's press
                return JSONResponse(await board_hand(call, h.repo_facts, body))
            line = _row_line(body)
            board, text = str(body.get("board") or ""), str(body.get("text") or "")
            if not board or not text:
                raise HTTPException(400, "a board row's act names the board and the item's text")
            due = str(body.get("due") or "").strip() or None
            # a snooze with no date is the fold's *now* (§4.5a, TD-1349): the agent writes its own today
            more: dict[str, Any] = {}
            if what == "decide" and body.get("not_clear"):
                # **Not clear** (§4.10 rule 6, TD-1853): the fixed answer, whatever the line offers; the agent checks
                # the kind on the line it finds on origin's head, never one the page sent
                answers = body.get("answers")
                more = {"answer": board_mod.NOT_CLEAR, "answers": [str(a) for a in answers or ()]}
            elif what == "decide":
                # §4.5a **answers** / **Go with it** (§4.4 *Decide*, TD-255): the answer pressed and
                # the item's `answers` as the reader gave them to the row, as a Reply's `refs` are
                # handed; the agent refuses an answer that is not one of them word for word
                answer = str(body.get("answer") or "").strip()
                answers = body.get("answers")
                form = _form_index(body)
                # a form's press may carry empty words: the agent refuses them in the design's words, *<head>
                # needs its words* (§4.4 *A form's press is the decide*, TD-1698)
                if (not answer and form is None) or not isinstance(answers, list):
                    raise HTTPException(400, "a decide names the answer and the item's answers")
                more = {"answer": answer, "answers": [str(a) for a in answers]}
                if form is not None:
                    more["form"] = form
                if not answers and " ".join(answer.split()) == board_mod.HAVE_A_SESSION:
                    # **Have a session do it** (§4.5 screen 12, TD-1624): a stale press where no lane would take
                    # the work is refused here, by the function the button's draw reads
                    want = Path(board).expanduser().resolve()

                    def board_root() -> str:
                        roots = [Path(r) for r in hosts.local_host().repos()]
                        return next((str(r) for r in roots if (r / workorders.board_rel(r)).resolve() == want), "")

                    # a board no registered checkout holds is refused by the agent's own lookup (`_board_root`)
                    root = await asyncio.to_thread(board_root)
                    org, _notes = await asyncio.to_thread(org_here)
                    if root and (why := await asyncio.to_thread(road_refusal, org, root, "session", host_name())):
                        raise HTTPException(409, why)
            key = str(body.get("key") or "").strip()  # the row's id (§4.4 *A board line's id*, TD-603)
            more.update(_press_args(body))  # an operation, answered *running* past the page's wait (TD-3193)
            if what == "decide" and body.get("not_clear"):
                # the count's target, `<decide|act> <repo>:<key> -`, recorded by the home as the press lands (§4.4,
                # TD-3496): a line pressed without a key leaves it the gap the written line's key fills
                kind = "act" if str(body.get("kind") or "").lower() == "act" else "decide"  # the row's, for the count
                name = await asyncio.to_thread(_repo_of_board, board)
                target = f"{kind} {name}:{key or '{key}'} -"
                more["witness"] = {"word": "not-clear", "target": target}
            if what == "decide":
                more.update(await hand_of(body))
            got = await call("board_edit", board=board, line=line, text=text, action=what, due=due, key=key, **more)
            return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})
        if action == "ledger":
            # design §4.5a **Inbox row: ledger entry** (§4.5 screen 6, TD-565): an answer by its index,
            # **Go with it** (`go`) or a Reply's `words`, for the entry `id` in the checkout `repo`; the
            # home reads the entry from its repo facts and writes one decided board line, or refuses
            repo, ref = str(body.get("repo") or "").strip(), str(body.get("id") or "").strip()
            if not repo or not ref:
                raise HTTPException(400, "a ledger answer names the repo and the entry")
            more: dict[str, Any] = {}
            if body.get("lift"):
                # **Lift the hold** (§4.4 *Board write-back*: *Lift the hold is a lift on the press*, TD-1829): the
                # gate lifted on the press, no line written; any words are ignored, and a Queue tree row's bare repo
                # name is resolved to its checkout as a road's is
                if not repo.startswith(("/", "~")):
                    repo = next((str(p) for p in hosts.local_host().repos() if Path(p).expanduser().name == repo), repo)
                # **Go now** (§4.4 *Go now lifts the design and its builds*, TD-2027): the held builds the page drew,
                # always sent, so a set that changed since is the home's 409
                got = await call(
                    "ledger_decide", repo=repo, id=ref, lift=True, builds=_lift_builds(body), **_press_args(body)
                )
                return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})
            if lift_msg := str(body.get("lift_reply") or "").strip():
                # a `blocked` outcome's **Lift the hold** (§4.4 *The outcome's lift and reply*, TD-1879): one request,
                # the entry's lift and then the person's reply to the question `lift_reply` names
                got = await call(
                    "ledger_lift_reply", repo=repo, id=ref, msg=lift_msg, builds=_lift_builds(body), **_press_args(body)
                )
                return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})
            if road := str(body.get("road") or ""):
                # **Done…** / **Back to design…** (§4.5 screen 12 *any open row*, TD-905): refused here where
                # nobody would read the line; the home tells and writes it
                if not repo.startswith(("/", "~")):  # a Queue row names its repo: the registered checkout's name
                    repo = next((str(p) for p in hosts.local_host().repos() if Path(p).expanduser().name == repo), repo)
                org, _notes = await asyncio.to_thread(org_here)
                if why := await asyncio.to_thread(road_refusal, org, repo, road, host_name()):
                    raise HTTPException(409, why)
                got = await call(
                    "ledger_decide",
                    repo=repo,
                    id=ref,
                    road=road,
                    words=str(body.get("words") or ""),
                    **_press_args(body),
                )
                return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})
            if body.get("not_clear"):
                # **Not clear** (§4.10 rule 6, TD-1853): the fixed words as every Reply on an entry, then the count
                name = Path(repo).expanduser().name or "-"
                # witnessed by the home once the operation ends done (§4.4, TD-3193), as a board line's Not clear
                wit = {"word": "not-clear", "target": f"entry {name}:{ref} -"}
                got = await call(
                    "ledger_decide", repo=repo, id=ref, words=LEDGER_NOT_CLEAR, witness=wit, **_press_args(body)
                )
                return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})
            if body.get("go"):
                more["go"] = True
            elif body.get("until"):
                # **Not yet** with a day of the person's picking (§4.4b): the home refuses a day not after today
                more["until"], more["words"] = str(body["until"]).strip(), str(body.get("words") or "").strip()
            elif body.get("answer") is not None:
                try:
                    more["answer"] = int(body["answer"])
                except (TypeError, ValueError):
                    raise HTTPException(400, "a ledger answer is the answer's index") from None
            elif (form := _form_index(body)) is not None:
                # a form's press, filled by the agent with the words, empty ones refused there (TD-1698)
                more["form"], more["words"] = form, str(body.get("words") or "").strip()
            else:
                words = str(body.get("words") or "").strip()
                if not words:
                    raise HTTPException(400, "a ledger Reply needs its words")
                more["words"] = words
            got = await call("ledger_decide", repo=repo, id=ref, **more, **_press_args(body))
            return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})
        if action == "dismiss":
            # design §4.10 *The Inbox is a queue* (TD-079 step 2): **Dismiss** and **Dismiss all**.
            # A **list of ids**, because *Dismiss all* dismisses the entries **this browser has on
            # screen** — mail that arrived after the page was drawn is exactly what must not go
            # unseen — and the ids are the browser's, mail (`m-`) and trail (`t-`) alike. The agent
            # refuses an id that is still an open question, naming it; that comes back as the toast.
            raw = body.get("msg")
            ids = [str(x).strip() for x in (raw if isinstance(raw, list) else [raw]) if str(x or "").strip()]
            if not ids:
                raise HTTPException(400, "dismiss names the entries to dismiss, by id")
            got = await call("inbox_dismiss", msg=ids)
            return JSONResponse({"ok": True, **got})
        if action == "killed_dismiss":
            # design §4.5a **Inbox row: sessions killed** (TD-2820): **Dismiss**, the person's own, by the incident's
            # key; it changes no session
            key = str(body.get("key") or "").strip()
            if not key:
                raise HTTPException(400, "killed_dismiss names the incident's key")
            got = await call("killed_dismiss", key=key)
            return JSONResponse({"ok": True, **got})
        if action in ("notice_offer", "notice_dismiss"):
            # design §4.5a **Queue card, Inbox row: a notice** (TD-3599): the person's own, on the record alone
            root, key = str(body.get("root") or "").strip(), str(body.get("key") or "").strip()
            if not root or not key:
                raise HTTPException(400, f"{action} names the notice's repo and key")
            more = {"reason": str(body.get("reason") or "")} if action == "notice_dismiss" else {}
            got = await call(action, root=root, key=key, **more, **_press_args(body))
            return JSONResponse({"ok": True, **(got if isinstance(got, dict) else {})})
        if action == "pr_hand":
            # design §4.5a **Inbox row: another login's PR** (§4.4, TD-3151): **Hand over**, the person's own, gives the
            # PR to the sessions at the head the row was drawn from; a refusal comes back in the agent's words
            repo, n = str(body.get("repo") or "").strip(), body.get("n")
            if not repo or not isinstance(n, int):
                raise HTTPException(400, "pr_hand names the repo and the pull request's number")
            got = await call("pr_hand", repo=repo, n=n, head=str(body.get("head") or ""))
            return JSONResponse({"ok": True, **got})
        if action == "attention_snooze":
            # design §4.5a **Inbox row: state** / §4.10: a **state row's** snooze — `stalled?` and
            # unpushed work, the two that are not on the tool's clock. It is keyed on the record
            # **and the row kind**, because a session's permission and its stalled row are two rows
            # and snoozing one is not snoozing the other; no `until` is the clear (a snoozed row's *now*).
            sid, kind = str(body.get("id") or "").strip(), str(body.get("kind") or "").strip()
            if not sid or not kind:
                raise HTTPException(400, "a state row's snooze names the session and the row kind")
            got = await call("attention_snooze", id=sid, kind=kind, until=str(body.get("until") or "").strip() or None)
            return JSONResponse({"ok": True, **got})
        if action == "promote":
            # design §4.5a **Inbox row: promote** (§6 *Promote*, TD-132 slice 3): **Promote** presses
            # the `promote` RPC with main's head, the person's own, which the agent refuses to a session;
            # a refusal — the tree, a run in flight — comes back in its words and is drawn in place. There
            # is no Dismiss (TD-1554): a failure never refuses the press, which clears it as it starts.
            # **Promote `<sha7>`** (§6 *The newest green commit*, TD-2406) sends `green` and the commit it showed: a
            # forward promote of that commit, refused in §6's words where it is no longer the one to make live
            repo = str(body.get("repo") or "").strip()
            if not repo:
                raise HTTPException(400, f"{action} names the repo")
            if body.get("green"):
                sha = str(body.get("sha") or "").strip().lower()
                if not sha:
                    raise HTTPException(400, "Promote <sha7> names the commit it shows")
                got = await call(action, repo=repo, green=True, sha=sha)
            else:
                got = await call(action, repo=repo)
            return JSONResponse({"ok": True, **got})
        if action == "ci_rerun":
            # design §4.5a **Inbox row: CI not starting** (TD-687): **Re-run** is the person's own, served
            # by the home alone, which re-runs every run the row names and answers how many it asked for
            # and how many GitHub refused; a refusal (no row, nothing to re-run, a node) in its words
            owner = str(body.get("owner") or "").strip()
            if not owner:
                raise HTTPException(400, "ci_rerun names the account")
            got = await call("ci_rerun", owner=owner)
            return JSONResponse({"ok": True, **got})
        if action == "prefs_interview":
            # design §4.5a Settings page **Director** card → **Interview** (§4.9b *The interview*, TD-663): the person's
            # own interactive session in the home directory with `interview.md` filled, its Focus opened by the page
            from shiftlead import prefs as prefs_mod

            prompt = await asyncio.to_thread(prefs_mod.interview_prompt)
            more: dict[str, Any] = await asyncio.to_thread(prefs_mod.home_target)
            # the person's own (§4.9b, review of #5163), a start: an operation (§4.4)
            s = await call(
                "prefs_interview",
                prompt=prompt,
                adapter=profiles_mod.DEFAULT_ADAPTER,
                **more,
                **_press_args(body),
            )
            if running := _still_running(s):  # its id is the operation's result, which the page waits for
                return JSONResponse({"ok": True, **running})
            return JSONResponse({"ok": True, "id": s["id"], "name": s.get("name")})
        if action in ("prefs_accept", "prefs_discard", "prefs_groom"):
            # design §4.5a **Inbox row: preferences proposed** and the Director card's **Groom now** (§4.9b, TD-663):
            # the person's own; Accept's refusal (an edit not committed, a clone behind) is the row's error line.
            # Accept and Discard name the proposal pressed on (`at`), and Accept the person's layer file as `ao prefs
            # accept` reads it, so it needs no director record (review of #5163)
            from shiftlead import prefs as prefs_mod

            more = {"at": str(body["at"])} if action != "prefs_groom" and body.get("at") else {}
            if action == "prefs_accept":
                more.update(await asyncio.to_thread(prefs_mod.home_target))
                more.update(_press_args(body))  # a fetch and a commit: an operation (§4.4)
            got = await call(action, **more)
            return JSONResponse({"ok": True, **got})
        if action == "suspend":
            # design §4.8a *An alarm's answers* (TD-077 a2): **Suspend** — a person's own act, and
            # refused to every session by the agent for the reason `identity_ack` is, turned around:
            # a session that could suspend could stop its rival. Caller-less, like every control on
            # this page; `why` is left to the agent, which composes it from the alarm's own words.
            who = str(body.get("id") or "").strip()
            if not who:
                raise HTTPException(400, "suspend names the session to suspend")
            got = await call("suspend", id=who)
            return JSONResponse({"ok": True, **got})
        if action == "identity_log":
            # design §4.5a **Inbox row: identity alarm** (§4.8a *An alarm's answers*, TD-077 b):
            # **Log TD** hands the record's alarms to the session that answers for it, as mail from
            # the person that owes an outcome, and clears the list. The agent picks the controller
            # and composes the words; the page names nobody. A controller that went between the
            # draw and the press is refused by the agent in words, which is the toast.
            who = str(body.get("id") or "").strip()
            if not who:
                raise HTTPException(400, "Log TD names the session whose alarms it hands on")
            got = await call("identity_log", id=who)
            return JSONResponse({"ok": True, **got})
        if action == "identity_ack":
            # design §4.5a **Inbox row: identity alarm** (§4.8a, TD-077 step 2): a person has seen
            # the alarms and decided what they were, so the list is cleared and the row leaves.
            # Caller-less like every other control here — the agent refuses it to every session,
            # and the log keeps every alarm, so acknowledging loses nothing.
            got = await call("identity_ack", id=str(body.get("id") or "").strip() or None)
            return JSONResponse({"ok": True, **got})
        if action == "reply":
            ref = str(body.get("reply_to") or "").strip()
            if not ref:
                raise HTTPException(400, "a reply names the entry it answers")
            # design §4.5a **Inbox row: suggested answers** (§4.10, TD-070): a press sends **the
            # index**, never the label. The text is looked up here, from the entry the home holds,
            # so a tampered DOM cannot make the person "say" something else under a given index —
            # and the RPC re-checks that the two agree, because this route is not the only caller.
            answer = body.get("answer")
            text = str(body.get("text") or "")
            if answer is not None:
                if isinstance(answer, bool) or not isinstance(answer, int):
                    raise HTTPException(400, "a suggested answer is picked by its index")
                held = next((e for e in (await call("inbox", id=PERSON))["entries"] if e.get("id") == ref), None)
                # the labels alone (§4.10 *The answers' split*, TD-913): what the home matches the index by
                offered = suggested_answers({"answers": (held or {}).get("answers")})
                if not 0 <= answer < len(offered):
                    raise HTTPException(400, "that is not one of the suggested answers")
                text = offered[answer]
            # a form's press (§4.10 *A form is filled, never pressed*, TD-1698): its index and the typed words; the
            # home puts the head back and refuses an empty fill in its own words
            more = {"form": form} if (form := _form_index(body)) is not None else {}
            if "builds" in body:  # a lifting answer's **Go now** (§4.4 *Go now lifts the design*, TD-2027)
                more["builds"] = _lift_builds(body)
            # an orphaned question's answer is a press as an operation (§4.4, TD-3242): the page sends `op` for one
            more.update(_press_args(body))
            if body.get("remember") is True:  # **Remember this** (§4.9b, TD-663): the person's tick on the compose
                more["remember"] = True
            got = await call("msg", text=text, kind="reply", reply_to=ref, answer=answer, **more)
            if "entry" not in got:
                # an orphaned question's answer (§4.10, TD-216): no reply entry — it went on the board
                # and to the holders, and `note` is the toast's sentence, the standing as a result
                return JSONResponse({"ok": True, **got})
            # a lifting answer (§4.10 *An `ask` that lifts the person's gate*, TD-1833): the toast's *hold lifted…*
            lifted = {k: got[k] for k in ("lifted", "lifted_before") if got.get(k)}
            return JSONResponse({"ok": True, "id": got["entry"]["id"], "delivered": got["delivered"], **lifted})
        if action == "unmail":
            ref = str(body.get("msg") or "").strip()
            if not ref:
                raise HTTPException(400, "delete needs the entry's id")
            got = await call("inbox_delete", msg=ref)
            # design §4.10 *Deleting is declining*: on an open `ask` or `steer` the entry is not
            # stripped — it closes as `declined`, the asker is told, and it stays for retention.
            # a Delete drawn while open on an entry its sender since withdrew removes it, and the
            # page says so: the closed branch's `closed_reason` passes through (§4.10, TD-1382)
            return JSONResponse(
                {
                    "ok": True,
                    "unread": got["unread"],
                    "declined": bool(got.get("declined")),
                    "closed_reason": got.get("closed_reason"),
                }
            )
        raise HTTPException(404, f"no action {action}")


def _stream_routes(app: FastAPI, h: SimpleNamespace) -> None:  # noqa: C901 — whole: it only registers this page's routes, and each of them is counted by itself
    """The two websockets: the events stream and the terminal."""
    call, render_card, seats_of, heads = h.call, h.render_card, h.seats_of, h.heads

    # -- live state ------------------------------------------------------------------------------

    # -- the events stream: one subscriber, fanned out (§4.4 *Per-session views*, TD-617) ----------

    async def fan_seed() -> SimpleNamespace:
        # A delta carries one record, but membership is read across records (design §4.8): a card's
        # *under* chip names its controllers, which live on other records. So the run keeps the
        # fleet it has already been told about — seeded once, then updated by the very deltas it is
        # rendering — rather than re-listing per event.
        known: dict[str, dict[str, Any]] = {}
        # whether each of the seed's four reads was answered: a load takes a reading only where its read was, and
        # nothing pushed later makes a failed one whole (§4.5 *The Sessions page's own time*, TD-4743)
        had = dict.fromkeys(("list", "usage", "repos", "doing"), False)
        with contextlib.suppress(Exception):
            known = {o["id"]: o for o in await call("list")}
            had["list"] = True
        # the repo facts and the doing log (TD-176): seeded once, then kept by their own events, so
        # a session delta redraws the summaries without asking the agent again; read without what the
        # pages it feeds omit, as its `repos` events are sent (TD-754)
        repos: dict[str, Any] = {}
        doing: dict[str, Any] = {}
        token = _REPOS_MEMO.set({"omit": REPOS_OMIT_PAGE})
        try:
            with contextlib.suppress(Exception):
                repos = await h.repos()
                had["repos"] = True
            with contextlib.suppress(Exception):
                doing = await call("doing_log")
                had["doing"] = True
        finally:
            _REPOS_MEMO.reset(token)
        acct_of: dict[str, str] = {}  # profile → the account chip it is drawn on (TD-122)
        with contextlib.suppress(Exception):
            for name, acc in usage_accounts(await call("usage")).items():
                for p in acc["profiles"]:
                    acct_of[p["name"]] = name
            had["usage"] = True
        # the profiles whose usage moved, read once a burst settles (TD-2509), and the teams whose settings a
        # stamp moved past: each read beside the steps (TD-2500)
        # what moved and when, by this process's monotonic clock, streams or none: what a stream that joins a live
        # run is sent (§4.5 *The Repo page's own time*, TD-4774)
        return SimpleNamespace(
            known=known,
            repos=repos,
            doing=doing,
            had=had,
            acct_of=acct_of,
            usage_profiles=set(),
            settings_due=set(),
            marks_due=False,
            seeded=time.monotonic(),
            drawn={},  # id → when the record was last drawn, or would have been with a page open
            reshaped={},  # id → when it last changed its place
            went={},  # id → when it went, dropped if it comes back
            roots_at={},  # root → when its reading differed from the one held, or went
            listed_at={},  # repo name → when an event last named it in `lists` (§4.5 *The Repo page's own time*)
            profiles_at={},  # profile → when a `usage` event last told of it
        )

    async def fan_regroup(st: SimpleNamespace) -> Making:
        return await heads(st.known, st.repos, st.doing, wrap=Making)

    async def card_delta(s: dict[str, Any], st: SimpleNamespace) -> dict[str, Any]:
        """One record's delta — its view, compact form and rank — computed once however many pages are
        connected (TD-617). A light stream focused on the record takes it as it is; a full stream takes
        `card_event`'s form of it."""
        v = view(
            s,
            list(st.known.values()),
            icons=await role_icons([s]),
            seats=await seats_of([s]),
            repos=st.repos,
            waits=await h.person_waits(),
        )
        team_def = (await h.defs()).teams.get(str(v.get("team") or ""))  # its repo is the definition's (TD-725)
        compact_in(v, st.known.values(), st.repos, team_def.repo if team_def else "")
        # the view's rank, the card's: waiting and own work move it; the unseen mark sorts within it (TD-1228)
        return {"event": "session", "id": s["id"], "state": s["state"], "rank": v["rank"], "session": v}

    lanecount = templates.get_template("lanecount.html").module.span

    def card_event(delta: dict[str, Any]) -> Card:
        """A record's delta as a full stream takes it: the card's markup in the view's place, which its page
        never reads (§4.5 *What an open page is sent*, TD-4810), with the lane count it draws."""
        event = {k: v for k, v in delta.items() if k != "session"}
        v = delta["session"]
        return Card(event, render_card(v), str(lanecount(v.get("lane_count"))))

    async def fan_kin(run: Any, s: dict[str, Any], was: dict[str, Any]) -> None:
        """Focus's members and its *under* chip are read across records (§4.4 *Per-session views*,
        TD-617): a Focus page is sent its own record's delta again when the record that moved, or
        went, is one of its controllers or members, from the fleet the run keeps — so the page reads
        no `/api/sessions` on a peer's delta. `was` is the record before this delta, so a member
        just released still redraws the list it left."""
        st = run.state
        for f in sorted({x.focus for x in run.light(other=s["id"]) if x.focus}):
            mine = st.known.get(f)
            if mine and (
                s["id"] in (mine.get("controllers") or [])
                or f in (s.get("controllers") or [])
                or f in (was.get("controllers") or [])
            ):
                run.to_all(run.light(focus=f), await card_delta(mine, st))

    async def defined_repos() -> dict[str, str]:
        return {t: str(d.repo) for t, d in (await h.defs()).teams.items() if d.repo}

    def named(st: SimpleNamespace, *names: Iterable[str]) -> list[str]:
        """The repos of an event's `lists`, noted with when they were named, streams or none."""
        out = sorted(set().union(*names))
        now = time.monotonic()
        for n in out:
            st.listed_at[n] = now
        return out

    def joined(run: Any, s: Stream) -> None:
        """A full stream that joined is told the repos whose lists moved since its page was asked for (TD-4775)."""
        st = run.state
        if s.ended or s.light:
            return
        since = s.asked if s.asked is not None and s.asked >= st.seeded else None
        every = [str(r["name"]) for r in st.repos.values() if isinstance(r, dict) and r.get("name")]
        if names := listnews.named_since(st.listed_at, since, every):
            s.put(json.dumps({"event": "joined", "lists": names}))

    def with_lists(ev: dict[str, Any], names: list[str]) -> dict[str, Any]:
        return {**ev, "lists": names} if names else ev

    def catch_up(run: Any, s: Stream) -> None:
        """A stream that joined a seeded run (TD-4774): one event per thing it is due, behind what already waits, so
        no page waits on another's joining. Due is what was noted at or after its page was asked for; where that is
        unknown or before the seeding, every record kept and everything noted since. What a kept run's minute left
        unasked is asked now."""
        st = run.state
        if s.ended:
            return
        since = s.asked if s.asked is not None and s.asked >= st.seeded else None
        joined(run, s)

        def due(at: float) -> bool:
            return since is None or at >= since

        def put(**of: Any) -> None:
            run.waiting.put({"event": "catchup", "stream": s, "since": since, **of})

        for root in [r for r, at in st.roots_at.items() if due(at)]:
            put(root=root)
        records = [i for i in st.known if since is None or due(st.drawn.get(i, 0.0))]
        if s.light and s.focus in st.known and s.focus not in records:
            records.append(s.focus)  # a Focus page's own, whose members may have moved
        for sid in records:
            put(record=sid)
        for sid in [i for i, at in st.went.items() if due(at)]:
            put(gone=sid)
        st.usage_profiles.update(p for p, at in st.profiles_at.items() if due(at))
        ask_unasked(run)

    def ask_unasked(run: Any) -> None:
        """What the events of a run with no stream left to be asked (TD-4774)."""
        st = run.state
        if st.usage_profiles:
            run.soon("usage", lambda: usage_redraw(run), USAGE_SETTLE)
        if st.settings_due:
            run.soon("settings", lambda: settings_redraw(run), 0)
        if st.marks_due:
            st.marks_due = False
            run.beside_task(h.home_reading(fresh=True))

    def repos_event(root: str, reading: Any) -> dict[str, Any]:
        """A repo's `repos` event as every stream is sent it: the root and its PR marks alone (TD-4810)."""
        return {"event": "repos", "root": root, "pr_marks": None if reading is None else repo_pr_marks(root, reading)}

    async def catch_up_one(run: Any, ev: dict[str, Any]) -> None:
        """One thing a joined stream is due, as the event it would have been, as it now stands."""
        st, s = run.state, ev["stream"]
        if s.ended:
            return
        if (root := ev.get("root")) is not None:
            s.put(json.dumps(repos_event(root, st.repos.get(root))))
        elif (sid := ev.get("gone")) is not None:
            if sid in st.known:
                return
            msg = {"event": "gone", "id": sid}
            if s.light:
                s.put(json.dumps(msg))
            else:
                await run.to_one(s, msg, always=True)
        elif (rec := st.known.get(sid := ev["record"])) is not None:
            if s.light and sid != s.focus:
                s.put(json.dumps({"event": "session", "id": sid, "state": rec["state"]}))
                return
            delta = await card_delta(rec, st)
            if s.light:
                s.put(json.dumps(delta))
                return
            since, card = ev["since"], card_event(delta)
            always = since is not None and st.reshaped.get(sid, 0.0) >= since
            await run.to_one(s, card.event, always=always, card=card)

    async def fan_step(run: Any, ev: dict[str, Any]) -> None:  # noqa: C901 — TD-3732
        st = run.state
        known, repos, doing = st.known, st.repos, st.doing
        if ev.get("event") == "join":
            catch_up(run, ev["stream"])
        elif ev.get("event") == "catchup":
            await catch_up_one(run, ev)
        elif ev.get("event") == "session":
            s = ev["session"]
            was = known.get(s["id"]) or {}
            names: list[str] = []
            if listnews.moved_lists(was, s):
                defined, switched = await defined_repos(), uiconf.switched_teams()
                before = listnews.record_repos(was, repos, known.values(), defined, switched) if was else set()
                after = listnews.record_repos(s, repos, {**known, s["id"]: s}.values(), defined, switched)
                names = named(st, before, after)
            known[s["id"]] = s
            reshaped = not was or any(s.get(k) != was.get(k) for k in SHAPE_KEYS)
            st.went.pop(s["id"], None)
            if s != was:
                st.drawn[s["id"]] = time.monotonic()
                if reshaped:
                    st.reshaped[s["id"]] = st.drawn[s["id"]]
            stirred = reshaped or any(s.get(k) != was.get(k) for k in LIGHT_KEYS)
            moved = s.get("run_until") != was.get("run_until")
            if s.get("team") and moved and s.get("run_until") != uiconf.team_until(str(s["team"])):
                # a team's stop time stamps its members while the Save that moved it is still in
                # flight: read the settings again, or the compact line compares the new stamp with
                # the old time and says it differs (TD-337) — beside the steps, the team's cards and
                # the headers redrawn once it is read (TD-2500)
                st.settings_due.add(str(s["team"]))
                if run.live:  # with no stream, the next to join asks
                    run.soon("settings", lambda: settings_redraw(run), 0)
            # a light stream (the Focus and Inbox pages) hears that another record moved, not what it
            # now looks like: they re-read what they draw (TD-572)
            if stirred:
                run.to_all(run.light(other=s["id"]), {"event": "session", "id": s["id"], "state": s["state"]})
            try:
                focused = run.light(focus=s["id"])
                if not focused and not run.full:
                    return
                delta = await card_delta(s, st)
                run.to_all(focused, delta)
                # `groups` ride on a delta that can move them (design §4.5a **team groups**): a badge or a
                # `controllers` change on one record can move a card, change a lead, or turn grouping on
                # or off for the whole page, and only the server sees the fleet. Any other delta marks
                # them for the flush. A reshaping delta carries them even when a flush already sent this
                # reading: a new card is placed by its own delta's groups.
                if run.full:
                    card = card_event(delta)
                    card.event = with_lists(card.event, names)
                    await run.to_full(card.event, always=reshaped, card=card)
            finally:
                # after the record's own fan-out, so a kin view that fails to draw costs only itself
                if stirred:
                    await fan_kin(run, s, was)
        elif ev.get("event") in ("repos", "doing"):
            # A checkout's repo facts changed (design §4.4 *Repo facts*, TD-176), or a team member said
            # what it is doing (§4.8 *the doing log*): kept here, passed on (the doing event as the agent sent
            # it, the repo's as its marks), and the groups marked for the flush, so the team cards' summaries
            # redraw (TD-176 slice 3).
            if ev["event"] == "repos":
                root = str(ev.get("root"))
                if ev.get("repo") != repos.get(root):
                    st.roots_at[root] = time.monotonic()
                names = []
                held_reading = repos.get(root)
                if listnews.reading_differs(held_reading, ev.get("repo")):
                    name = (ev.get("repo") or held_reading or {}).get("name")
                    names = named(st, {str(name)} if name else set())
                if ev.get("repo") is None:
                    repos.pop(root, None)
                else:
                    repos[root] = ev["repo"]
                # no page draws from a repo's facts on the stream, which run to most of a megabyte a push: every
                # stream gets the root and the marks alone (`pr_marks: null` for a dropped repo; TD-4810) —
                # still on every push, which the Inbox re-reads its boards on (TD-670)
                # the PR marks are the repo's, sent once for every page (§4.4 *Per-session views*, TD-617): a card
                # looks its PRs up here, no session view carries them
                marked = repos_event(root, ev.get("repo"))
                run.to_all(run.light(), marked)
                run.to_all(run.full, with_lists(marked, names))
            else:
                if isinstance(entry := ev.get("entry"), dict):
                    # the host agent's keep rule (§4.8 *the doing log*, TD-702), by this process's clock. A line said
                    # between the subscribe and the seed is in both, and is kept once (TD-4743)
                    team = str(ev.get("team"))
                    line = [entry.get(k) for k in ("id", "at", "text")]
                    if not any([e.get(k) for k in ("id", "at", "text")] == line for e in doing.get(team, [])):
                        doing[team] = doing_kept([*doing.get(team, []), entry], datetime.now(UTC))
                team = str(ev.get("team") or "")
                defined = await defined_repos()
                names = named(st, listnews.team_repos(team, repos, known.values(), defined, uiconf.switched_teams()))
                run.to_all(run.light(), ev)
                run.to_all(run.full, with_lists(ev, names))
            if run.full:
                run.mark()
        elif ev.get("event") == "op":
            # a press's operation moved (§4.4 *A press is an operation*, TD-3193): passed to every page as it comes,
            # the page that waits on it ending its press by it, and the rows build reading a failed one
            op = ev.get("op") or {}
            if run.live:
                await _marks_after_ops(h.home_reading, [op])
            elif op.get("kind") == "team_mark" and op.get("state") in ("done", "failed"):  # read as a stream joins
                st.marks_due = True
            run.to_all(run.live, {**ev, "op": opsmod.told(ev.get("op") or {})})
        elif ev.get("event") == "queue":
            # the Queue's reading moved (§4.4 *Each reading has one owner*, TD-769): a page drawing cards
            # re-reads them (the Repo page, TD-770); the reading itself stays at the home, a page asks
            run.to_all(run.live, {"event": "queue"})
        elif ev.get("event") == "intake":
            # what the person added moved (§4.9f *Entries to review*): the Queue reads the section again
            run.to_all(run.live, {"event": "intake"})
        elif ev.get("event") == "gone":
            # only a `gone` names a session; a `usage` event carries a profile, and popping on it
            # would one day evict a live session by coincidence
            went = str(ev.get("id") or "")
            names = []
            if went_rec := known.get(went):
                defined, switched = await defined_repos(), uiconf.switched_teams()
                names = named(st, listnews.record_repos(went_rec, repos, known.values(), defined, switched))
            gone_rec = known.pop(went, None)
            now = st.went[went] = time.monotonic()
            st.drawn.pop(went, None)
            st.reshaped.pop(went, None)
            for other in known.values():  # …and every card naming it as a controller is drawn again
                if went in (other.get("controllers") or []):
                    st.drawn[other["id"]] = now
            run.to_all(run.light(), ev)
            try:
                if not run.full:
                    return
                await run.to_full(with_lists(ev, names), always=True)
                # A card's *under* chip names another record, so the session that went is not the only
                # card now out of date: every card listing it as a controller has to be redrawn, or it
                # keeps naming and linking to a session that is gone until the page is reloaded (review
                # 2026-09-13).
                for other in list(known.values()):
                    if went in (other.get("controllers") or []):
                        run.to_cards(card_event(await card_delta(other, st)))
            finally:
                if gone_rec:
                    await fan_kin(run, gone_rec, gone_rec)
        elif ev.get("event") == "usage":
            # The agent pushes a profile's reading; the page draws **one chip per account** (§4.5a
            # **usage**, TD-122), regrouped from the whole reading and the gate's lines, two reads of the agent —
            # so a burst of events is read once, beside the steps, and a slow agent holds no delta behind them
            # (`usage_redraw`, TD-2509, TD-2500)
            st.usage_profiles.add(str(ev.get("profile")))
            st.profiles_at[str(ev.get("profile"))] = time.monotonic()
            if run.live:
                run.soon("usage", lambda: usage_redraw(run), USAGE_SETTLE)
        elif ev.get("event") == "redraw":
            # a reading the cards draw from moved beside the steps (`Run.reading_moved`, TD-2500): every record
            # (`ids: null`) is put back one step each, so the lock is never held for all of them; a record is drawn
            # again only where a page draws it, so none keeps the stale reading's
            if ev.get("ids") is None:
                for sid in list(known):
                    run.waiting.put({"event": "redraw", "ids": [sid]})
                return
            for sid in ev["ids"]:
                if (s := known.get(sid)) is None:
                    continue
                st.drawn[sid] = time.monotonic()
                focused = run.light(focus=sid)
                if focused or run.full:
                    delta = await card_delta(s, st)
                    run.to_all(focused, delta)
                    if run.full:
                        run.to_cards(card_event(delta))  # the groups are marked for the flush already
                await fan_kin(run, s, s)

    async def settings_redraw(run: Any) -> None:
        """The settings, read beside the steps for the teams whose stop time a member's stamp moved past (TD-337,
        TD-2500); their members' cards are redrawn and the headers marked (every card, too, when the read moves
        the settings: `uiconf.listen`)."""
        st = run.state
        if not run.live:
            return
        teams, st.settings_due = st.settings_due, set()
        with contextlib.suppress(Exception):
            uiconf.set_read(await call("settings"))
        run.reading_moved({i for i, r in st.known.items() if str(r.get("team") or "") in teams})

    async def usage_redraw(run: Any) -> None:
        """The account chips the profiles told of since the last read: `usage` and `gate` read once, then,
        under the run's lock, each account a told profile was on or is now on sent again, with the lowest
        line among the account's profiles and each profile's sessions on hover, grouped from the fleet
        this run keeps. A profile that went (`usage: null`) redraws the account it was on, or takes its
        chip off. The profiles are taken before the reads: one pushed during them is read again after
        (`Run.soon`), never lost."""
        st = run.state
        if not run.live:
            return
        profs, st.usage_profiles = st.usage_profiles, set()
        readings: dict[str, Any] = {}
        with contextlib.suppress(Exception):
            readings = await call("usage")
        with contextlib.suppress(Exception):
            readings = with_lines(readings, await call("gate"))
        async with run.lock:  # the fleet and `acct_of` are the steps'
            acct_of = st.acct_of
            was_on = {acct_of.pop(p, p) for p in profs}
            grouped = usage_accounts(readings, list(st.known.values()))
            for name, acc in grouped.items():
                for p in acc["profiles"]:
                    acct_of[p["name"]] = name
            now_on = {acct_of.get(p) for p in profs}
            for name in sorted((was_on | now_on) - {None}):
                run.to_all(run.live, {"event": "usage", "account": name, "usage": grouped.get(name)})

    # the run keeps the reading the Org, the Repo page and a card draw, so it is sent what they read (TD-754)
    # its headers' redraw gives way to the rows' build (TD-3463)
    def fan_seeded(run: Any) -> None:  # the streams that joined before the seeding (TD-4775)
        for s in run.live:
            joined(run, s)

    fan = Fanout(
        lambda: LocalClient(),
        fan_seed,
        fan_step,
        fan_regroup,
        omit=REPOS_OMIT_PAGE,
        clear=h.rows.clear,
        seeded=fan_seeded,
    )
    app.state.fan = fan  # the listener ends its kept run at shutdown
    h.fan = fan  # its fleet names a lead in the mode switch's answer (TD-2444)
    # §4.5 *A reconnect reloads once, never in a loop* (TD-694): a page opening `/events` in a loop is
    # one warning line, and the handler's own failure is logged, at most once a minute
    opens, events_failed = OpenRate(), Every(60.0)

    @app.websocket("/events")
    async def events(ws: WebSocket):
        await ws.accept()
        # `page` (the `v=` of the `app.js` the page loaded) and `at` (its path) are the client's word:
        # cut, keyed on as cut, and logged with `%r`
        page, at = (ws.query_params.get(k, "")[:SAID_MAX] for k in ("page", "at"))
        addr = ws.client.host if ws.client else ""
        if n := opens.opened(addr, at, time.monotonic()):
            serves = static_url("app.js").partition("?v=")[2]
            what = "events: %s opened /events %d times in 60s from %r (page %r, this UI serves %s)"
            log.warning(what, addr, n, at, page, serves)
        # `?light=1` is the Focus, Inbox, Queue and card pages' stream (TD-3329): no card markup and no groups, another
        # record's delta only when it can move something (`SHAPE_KEYS`), and `focus`'s own in full —
        # one Focus tab was otherwise as costly to the UI as a Sessions page (TD-572). Every stream is fed
        # by the one subscriber (`fan`), which computes each delta once (TD-617).
        st = Stream(
            ws,
            light=ws.query_params.get("light") == "1",
            focus=ws.query_params.get("focus") or "",
            page=page,
            at=at,
            asked=asked_at(ws.query_params.get("asked", "")),
        )

        async def gone() -> None:
            # The page sends one thing on this socket — whether its document is visible, for the
            # counts keeper's Looking (§4.10, TD-616) — so anything else that arrives is its
            # disconnect. Without this watch the handler noticed a closed tab only when the next
            # event's send failed — and uvicorn's shutdown waits on the handler, which is the UI's
            # 40 s stop (TD-058).
            while (got := await ws.receive()).get("type") != "websocket.disconnect":
                with contextlib.suppress(ValueError, TypeError, AttributeError):
                    said = json.loads(got.get("text") or "")
                    if isinstance(said, dict) and isinstance(said.get("visible"), bool):
                        h.counts.visible(ws, said["visible"])

        try:
            tasks = {asyncio.ensure_future(st.pump()), asyncio.ensure_future(gone())}
            try:
                # every page's stream carries the Inbox's counts, light or full (§4.4, TD-616); inside
                # the `try`, so a stream cancelled mid-join still leaves the keeper
                await h.counts.join(ws)
                h.rows.start()
                await h.rows.join(ws)  # the `rows` rev held now, which the page compares with its own (TD-3192)
                fan.join(st)
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                fan.leave(st)
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                await h.counts.leave(ws)
            for t in done:
                t.result()
        except (WebSocketDisconnect, AgentUnavailable, ConnectionError):
            pass
        except Exception:  # noqa: BLE001
            if events_failed.due(time.monotonic()):
                log.exception("the events handler failed")
            with contextlib.suppress(Exception):
                await ws.send_text(json.dumps({"event": "error", "text": FAILED}))
        finally:
            with contextlib.suppress(Exception):
                await ws.close()

    # -- terminal --------------------------------------------------------------------------------

    async def _term_line(ws: WebSocket, words: str, code: int) -> None:
        await ws.send_bytes(f"\r\n[shiftlead] {words}\r\n".encode())
        await ws.close(code=code)

    async def _term_waits(ws: WebSocket, words: str) -> None:
        # trying again helps (design §4.6 *A refusal says whether waiting helps*): the page writes the reason's line
        await ws.close(code=4503, reason=termwire.close_reason(words))

    def _term_message(msg: dict[str, Any]) -> Any:
        """A websocket message as the bridge takes it: keys (bytes or str), or a control message's dict."""
        if msg.get("bytes") is not None:
            return msg["bytes"]
        text = msg.get("text") or ""
        if text.startswith("{"):
            with contextlib.suppress(ValueError):
                return json.loads(text)
        return text

    async def _term_over_link(ws: WebSocket, sid: str, grid: tuple[int, int]) -> None:  # noqa: C901 — TD-3732
        """A machine node's terminal (design §4.6 *The terminal to a machine node travels over the node's link*): the
        home's agent asks the node for it, and this relays between it and the page's websocket."""
        opening = asyncio.ensure_future(TermClient.open(sid, "page", *grid))
        early: list[Any] = []  # what the page sent while the node was asked
        receiving: asyncio.Future[Any] | None = None
        term: TermClient | None = None
        try:
            while not opening.done():
                receiving = receiving or asyncio.ensure_future(ws.receive())
                done, _ = await asyncio.wait({opening, receiving}, return_when=asyncio.FIRST_COMPLETED)
                if receiving in done:
                    msg, receiving = receiving.result(), None
                    if msg.get("type") == "websocket.disconnect":
                        return  # the browser went: the `finally` closes the agent's connection
                    early.append(_term_message(msg))
            try:
                term = opening.result()
            except AgentUnavailable:
                await _term_waits(ws, "the host agent is not answering")
                return
            except AgentError as e:
                if e.data.get("waits"):
                    await _term_waits(ws, str(e))
                else:
                    await _term_line(ws, str(e), 4404)
                return
        finally:
            if receiving is not None:
                receiving.cancel()
            if term is None:  # the browser went, or the open was refused: nothing of it is left at the home
                opening.cancel()
                with contextlib.suppress(BaseException):
                    await (await opening).close()

        async def to_page() -> Any:
            while True:
                event = await term.receive()
                if event.kind == "b":
                    await ws.send_bytes(event.data)
                    await term.ack(len(event.data))
                elif event.kind == "t":
                    await ws.send_text(event.data)
                else:
                    return event

        async def from_page() -> None:
            while True:
                if early:
                    got = early.pop(0)
                else:
                    msg = await ws.receive()
                    if msg.get("type") == "websocket.disconnect":
                        return
                    got = _term_message(msg)
                if isinstance(got, dict):
                    if "seen" in got:
                        await term.seen()
                    else:
                        await term.text(json.dumps(got))
                else:
                    await term.keys(got.encode() if isinstance(got, str) else got)

        tasks = [asyncio.ensure_future(to_page()), asyncio.ensure_future(from_page())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            first = tasks[0] if tasks[0] in done else tasks[1]
            failed = first.exception()
            if isinstance(failed, AgentUnavailable):
                await _term_waits(ws, "the host agent is not answering")
                return
            if failed is not None or first is tasks[1]:
                return  # the browser went
            ended = first.result()
            if ended.data == "left":
                await ws.close()
            elif ended.data == "lost":
                await _term_waits(ws, ended.why)
            else:
                await _term_line(ws, f"this session's pane is gone ({ended.why}).", 4404)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await term.close()

    @app.websocket("/term/{sid}")
    async def term(ws: WebSocket, sid: str):  # noqa: C901 — TD-3732
        # No size comes from the query: the pty opens at the window's grid, read below (design §4.6, TD-1919),
        # and `cols` and `rows` on the address are ignored
        await ws.accept()
        try:
            s = await call("get", id=sid)
        except HTTPException as e:
            if e.status_code == 503:  # the host agent does not answer: trying again helps, for every session
                await _term_waits(ws, "the host agent is not answering")
            else:
                await _term_line(ws, str(e.detail), 4404)  # final: the client must not retry
            return
        sid = sid.removesuffix(f"@{host_name()}")  # a self-addressed id is this host's tmux session
        sock = os.environ.get("SHIFTLEAD_TMUX_SOCKET")
        inside: list[str] = []  # the `docker exec` prefix every tmux command takes for a container node's session
        inside_run: list[str] | None = None
        env = None
        host = s.get("host") or ""
        away = bool(host) and host != host_name()
        gone = s.get("state") == "closed" or not s.get("pane", True)  # no pane to attach (TD-023)
        if away and not gone:
            # Another host's session (design §4.6 *Which node is a machine node*, read from the home's `hosts.yml`):
            # a container node on this machine is reached by the command its reach gives, and any other over its link.
            if host not in await asyncio.to_thread(container_nodes):
                grid = settings_mod.terminal_grid(await asyncio.to_thread(settings_mod.load))
                await _term_over_link(ws, str(s["id"]), grid)
                return
            link_state = s.get("host_link") or {}
            reach = link_state.get("reach") or {}
            if not link_state.get("up") or not reach:
                await _term_waits(ws, await asyncio.to_thread(unreached_words, host, link_state))
                return
            road = terminal_road(reach)
            if road is None:
                await _term_line(ws, f"{no_road_words(host)}.", 4404)
                return
            sid, sock = naming.split_address(sid)[0], None  # the bare id, on the user's default server inside
            inside, inside_run, env = road.attach, road.run, road.env
        if gone:
            await _term_line(ws, "this session's pane is gone (see the banner).", 4404)
            return
        # design §4.6 *A read-only attach* (TD-096): the mode is read once, here, and a read-only attach
        # tells the page so in its first frame. A mode change re-attaches.
        read_only = bool(s.get("unattended"))

        async def recv() -> Any:
            while True:
                msg = await ws.receive()  # a disconnect arrives as a message, never as an exception here
                if msg.get("type") == "websocket.disconnect":
                    return None
                got = _term_message(msg)
                if not (isinstance(got, dict) and "seen" in got):  # a machine node's alone: never a pane's
                    return got

        # the pty opens at the window's grid; this is what it opens at when the window cannot be read
        grid = settings_mod.terminal_grid(await asyncio.to_thread(settings_mod.load))
        # the bridge is `sessionorc`'s (design §4.6 *One bridge, two places*); it serves until either side ends
        ending = await terminal.serve(
            sid,
            ws.send_bytes,
            ws.send_text,
            recv,
            grid=grid,
            socket_name=sock,
            inside=inside,
            inside_run=inside_run,
            env=env,
            read_only=read_only,
        )
        with contextlib.suppress(Exception):
            if ending.word == "dead":
                # A dead attach is final (TD-029): `tmux attach` exits non-zero when its session is gone,
                # and an attach that never painted a screen attached to nothing. Either way the record is
                # behind — retrying twice a second would print tmux's "can't find session" forever, which is
                # what Paul saw on 2026-09-10.
                await _term_line(ws, "this session's pane is gone (the attach ended immediately).", 4404)
            else:
                await ws.close()


app = create_app()


def main(argv: list[str] | None = None) -> int:
    import argparse

    from sessionorc import gil, hosts, stall
    from shiftlead.service import DEFAULT_BIND, DEFAULT_PORT, DEFAULT_ROUTE_PORT
    from shiftlead.ui import listener

    ap = argparse.ArgumentParser(prog="shiftlead-ui")
    ap.add_argument("--bind", default=DEFAULT_BIND, help="the plain port's address (design §4.5: never the LAN)")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="the plain port")
    ap.add_argument(
        "--route-port",
        type=int,
        default=DEFAULT_ROUTE_PORT,
        help="the route port a proxy is pointed at, always 127.0.0.1; 0 runs none (design §4.5b)",
    )
    ap.add_argument(
        "--allow-host",
        action="append",
        default=[],
        metavar="NAME",
        help="a name the plain port also serves, beside the loopback names (repeatable; design §4.5b)",
    )
    args = ap.parse_args(argv)
    gil.share()
    # lifespan="off" (in `listener.serve`): the app has no startup/shutdown handlers, and with lifespan on,
    # Ctrl+C makes uvicorn log a CancelledError traceback from starlette's lifespan task (seen 2026-09-06).
    asyncio.run(
        stall.watched(
            listener.serve(
                app,
                bind=args.bind,
                port=args.port,
                route_port=args.route_port,
                allow_hosts=args.allow_host,
                is_node=bool(args.route_port) and hosts.is_node(),
            )
        )
    )
    return 0


async def _wait_agent() -> bool:
    for _ in range(20):
        if paths.socket_path().exists():
            return True
        await asyncio.sleep(0.25)
    return False
