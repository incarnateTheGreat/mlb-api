"""Readable deterministic templates; score impact and attribution are separate facts."""

from app.models.game_evidence import InningAppearance, SelectedAppearance

OUTCOME_VERBS = {
    "single": "singled", "double": "doubled", "triple": "tripled",
    "home_run": "hit a home run", "walk": "walked", "intent_walk": "was intentionally walked",
    "hit_by_pitch": "was hit by a pitch", "strikeout": "struck out",
    "grounded_into_double_play": "grounded into a double play",
    "sac_fly": "hit a sacrifice fly", "sac_bunt": "recorded a sacrifice bunt",
}
RUN_LABELS = {1: "solo", 2: "two-run", 3: "three-run", 4: "four-run"}
OUT_MECHANISM_EVENTS = {
    "field_out", "force_out", "fielders_choice_out", "grounded_into_double_play",
    "double_play", "triple_play", "sac_fly", "sac_bunt",
}


def _ordinal(inning: int) -> str:
    words = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth",
             6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth"}
    if inning in words:
        return words[inning]
    suffix = "th" if 10 <= inning % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(inning % 10, "th")
    return f"{inning}{suffix}"


def _home_run_label(item: InningAppearance) -> str | None:
    """A score delta alone never establishes how many runs the home run drove in."""
    if (item.scoring_attribution != "verified" or item.runs_scored not in RUN_LABELS
            or item.credited_rbi != item.runs_scored or len(item.scoring_runners) != item.runs_scored):
        return None
    if not all(row.event == "home run" and row.rbi_credit for row in item.scoring_runners):
        return None
    return RUN_LABELS[item.runs_scored]


def _outcome_sentence(evidence: SelectedAppearance) -> str:
    item = evidence.appearance
    batter = "The batter" if item.batter == "Batter unavailable" else item.batter
    verb = OUTCOME_VERBS.get(evidence.event_type)
    if evidence.event_type == "home_run":
        label = _home_run_label(item)
        verb = f"hit a {label} home run" if label else "hit a home run"
    if _walk_off_hit(evidence):
        label = _home_run_label(item) if evidence.event_type == "home_run" else None
        outcome = f"{label} home run" if label else item.outcome
        verb = f"hit a walk-off {outcome}"
    when = f"in the {evidence.half} of the {_ordinal(evidence.inning)}"
    if verb:
        return f"{batter} {verb} {when}."
    return f"In the {evidence.half} of the {_ordinal(evidence.inning)}, the feed records {item.outcome} for {batter}."


def _walk_off_hit(evidence: SelectedAppearance) -> bool:
    """A walk-off during an appearance does not necessarily mean its hit caused it."""
    item = evidence.appearance
    if evidence.walk_off is None or evidence.event_type not in {"single", "double", "triple", "home_run"}:
        return False
    return bool(
        item.scoring_attribution == "verified" and item.runs_scored
        and item.credited_rbi == item.runs_scored == len(item.scoring_runners)
        and all(row.event == item.outcome and row.rbi_credit for row in item.scoring_runners)
    )


def _impact_sentence(evidence: SelectedAppearance) -> str | None:
    if evidence.walk_off is not None:
        ending = evidence.walk_off
        score = f"{ending.home_score}–{ending.away_score}"
        if _walk_off_hit(evidence):
            return f"The home side won {score}."
        return f"The home side won {score} on a walk-off during this appearance."
    impact = evidence.score_impact
    if impact is None:
        return None
    side = "away" if impact.half == "top" else "home"
    batting, other = ((impact.away_after, impact.home_after) if side == "away"
                      else (impact.home_after, impact.away_after))
    phrases = {
        "tying": f"tied the game at {batting}–{other}",
        "go_ahead": f"took a {batting}–{other} lead",
        "lead_extended": f"extended its lead to {batting}–{other}",
        "deficit_reduced": f"cut its deficit to {other}–{batting}",
    }
    # Do not attach the change causally to a hit: errors/passed balls can contribute.
    return f"During this appearance, the {side} side {phrases[impact.change]}."


def _scoring_sentences(item: InningAppearance) -> list[str]:
    if item.scoring_attribution != "verified":
        return []
    lines = [f"The batter was credited with {item.credited_rbi} RBI."]
    runners = item.scoring_runners
    if runners and all(row.event == item.outcome and row.rbi_credit for row in runners):
        names = [row.runner for row in runners]
        joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        lines.append(f"{joined} scored on the {item.outcome}.")
        return lines
    for runner in item.scoring_runners:
        article = "an" if runner.event == "error" else "a"
        event = runner.event if runner.event in {"catcher interference"} else f"{article} {runner.event}"
        credit = "with RBI credit" if runner.rbi_credit else "without RBI credit"
        lines.append(f"{runner.runner} scored on {event}, {credit}.")
    return lines


def _limitations(evidence: SelectedAppearance) -> list[str]:
    item = evidence.appearance
    lines = []
    runs = item.runs_scored or (evidence.score_impact.runs_added if evidence.score_impact else None)
    if runs and item.scoring_attribution != "verified":
        lines.append("Scoring attribution and RBI are unavailable; the score change alone does not establish their cause.")
    if evidence.event_type in {"strikeout", "strikeout_double_play"}:
        lines.append("This evidence does not establish whether the batter was retired or reached safely, "
                     "or whether the third strike was swinging, called, or legally caught.")
    elif evidence.event_type in OUT_MECHANISM_EVENTS:
        lines.append("The specific out sequence and retirement mechanisms are not established by this evidence.")
    return lines


def render_selected_appearance(evidence: SelectedAppearance) -> str:
    """Keep identity/freshness in structured evidence and citations, not the lead sentence."""
    if evidence.state != "completed" or evidence.appearance is None:
        return ("This plate appearance is still in progress; no completed outcome is established."
                if evidence.state == "in_progress" else
                "The feed does not establish a supported completed outcome for this exact selection.")
    lines = [_outcome_sentence(evidence)]
    impact = _impact_sentence(evidence)
    if impact:
        lines.append(impact)
    item = evidence.appearance
    if item.runs_scored and not _walk_off_hit(evidence) and not (evidence.event_type == "home_run" and _home_run_label(item)):
        count = item.runs_scored
        lines.append(f"{count} {'run scored' if count == 1 else 'runs scored'} during the appearance.")
    lines.extend(_scoring_sentences(item))
    lines.extend(_limitations(evidence))
    return " ".join(lines)