"""Code that lets an agent outside Tessa act on a running app, with Tessa proving what it claims.

P7.3 decisions, read from the code, not run. One line per module: decision, then why.

lab/contracts.py: reuse. Plain dataclasses and protocols, every import resolves.
lab/explore/assertions.py: reuse. Pure check of a typed assertion on a page snapshot.
lab/explore/candidates.py: reuse. Stores claims and detector hits as exploration candidates.
lab/explore/detectors.py: reuse. Console error, server error and boundary reach detectors.
lab/explore/errors.py: reuse. Non-retryable error types of the session and verify activities.
lab/explore/finding.py: reuse. Turns a replayed candidate into a finding candidate; fingerprint,
    classification and severity helpers match their callers.
lab/explore/guard.py: reuse. Refuses sign out, password fields, foreign origins and writes on a
    read-only run.
lab/explore/replay.py: repair. A recorded action that failed no longer makes the replay fail (it
    is skipped, as it was when the claim was made); the loader of recorded actions lives here.
lab/simulate/checker.py: repair. It called Tessa's judge model for judge criteria and for the
    dialogue, which breaks the rule that models only judge through the grading ladder. Judge
    criteria are now uncertain, the dialogue is skipped, and check_entries returns one outcome
    per criterion for the live check.
lab/simulate/criteria_checks.py: reuse. Text and tool criteria by code; judge_outcome added.
lab/simulate/outcomes.py, verdict.py: reuse. Pure roll-up of the five checks.
lab/simulate/sender.py: reuse. Sends one message over the http or sse adapter and records it as
    a step. It opens a new adapter for each turn, so a target that keeps no conversation state
    of its own sees every turn as a new conversation.
lab/simulate/session_record.py: reuse, trimmed. The judge-only fields were removed.
lab/simulate/steps.py, transcripts.py: reuse, trimmed. The judgement step and judge transcript
    helpers were removed with their only caller.
lab/simulate/replies.py, errors.py: reuse. Reply text and error types of the turn sender.
lab/simulate/judging.py, rubrics.py: removed. Only the old checker used them.
lab/redteam/*: keep as it is, no caller yet. The attack text comes from the probe corpus and the
    skeptic is a judge call through the grading ladder, so no Tessa model acts. Phase 7.8 decides
    whether it stays, together with the enum values.
lab/live/*: new. Caps, observation capping, claim validation, criteria parsing and the scenario
    document of a recorded flow; all pure.
activities/browser_session.py: reuse. Opens, acts in and closes a session; detectors run per
    action.
activities/explore.py, explore_models.py: reuse. Settles candidates nobody verified.
activities/verify.py: repair. Replays skip failed steps and the replay time limit grows with the
    number of recorded actions.
activities/simulate.py: repair. Built without a judge runner.
activities/session_queue.py: reuse. The per-worker queue every session activity must run on.
adapters/browser_session/actions.py: repair (outside lab). A read action built a wait_for step
    without the page state it needs, which the step schema rejects.
"""
