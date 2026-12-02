# Diagnostic Profile Schema

Use this schema for every evolved diagnostic task. The four profiles describe
task demand and exposure. They do not describe agent ability until joined to a
valid rollout outcome.

## Capability Profile

Keep the seven 0-5 capability dimensions and their anchored factors in
`capability_profile.json`. Use schema
`diagnostic_capability_profile.v3`. Capability intensity measures task demand,
not predicted success.

## Software Profile

```json
{
  "software_profile": {
    "software_id": "libreoffice_calc",
    "snapshot": "libreoffice_calc",
    "related_apps": ["libreoffice_calc"],
    "app_count": 1,
    "cross_app": false,
    "setup_source": "inherited",
    "source_task_validity": "valid"
  }
}
```

`source_task_validity` is `valid`, `unknown`, or `infeasible`. An infeasible
source uses `diagnostic_design.evolution_mode: "feasibility_repair"`; preserve
the lineage but replace the impossible request with the nearest feasible,
state-changing, verifiable task in the same software. The source observation
remains invalid as ability evidence, while the repaired descendant can become
valid evidence after verifier evolution and rollout.

## Feature Profile

```json
{
  "feature_profile": {
    "taxonomy_status": "grounded",
    "taxonomy_file": "libreoffice_calc.yaml",
    "dispatch_feature_area": "Spreadsheet/CopyPaste",
    "primary_feature": "Pivot_Tables/Creating_Pivot_Tables",
    "required_features": [
      {
        "category": "Pivot_Tables/Creating_Pivot_Tables",
        "operation": "Insert a pivot table via Insert > Pivot Table",
        "role": "primary"
      }
    ],
    "feature_count": 1,
    "cross_feature": false
  }
}
```

Use exact taxonomy category and operation strings. `taxonomy_status` is
`grounded`, `free_text`, or `missing`. A dispatch feature is a planning hint;
record it separately when the realized task uses a more accurate taxonomy leaf.

## Action Profile

```json
{
  "action_profile": {
    "schema_version": "diagnostic_action_profile.v1",
    "measurement_scope": "required_exposure",
    "required_action_families": [
      "click",
      "type",
      "shortcut",
      "menu_navigation",
      "dialog_entry",
      "drag",
      "scroll",
      "numeric_widget"
    ],
    "action_factors": {},
    "family_factors": {}
  }
}
```

Only use these canonical action families:

- `click`
- `type`
- `shortcut`
- `menu_navigation`
- `dialog_entry`
- `drag`
- `scroll`
- `numeric_widget`

Do not use aliases such as `keyboard_shortcut`, `sheet_navigation`,
`visual_inspection`, or `finish`. Put sheet/canvas context in factors. Task
design establishes required exposure only. Action success requires a later
trajectory observation; final-state score alone cannot identify which action
family failed.

After rollout, keep observed evidence outside the task-demand profile:

```json
{
  "action_observation": {
    "schema_version": "diagnostic_action_observation.v1",
    "measurement_scope": "observed_trace",
    "observed_action_counts": {"click": 12, "drag": 2},
    "observed_action_trace": [],
    "evidence_quality": {
      "primitive_actions": "high",
      "menu_and_dialog_context": "low"
    },
    "family_outcomes": {}
  }
}
```

Populate `family_outcomes` only when checkpoints or unambiguous trajectory
evidence localize success or failure. Do not copy the overall task outcome into
every required or observed action family.

## Validity

Record these independently:

```json
{
  "validity": {
    "source_task_status": "valid",
    "evolved_task_status": "feasible",
    "setup_status": "inherited_valid",
    "evaluator_status": "pending_evolution",
    "artifact_status": "proposal_ready_for_verifier"
  }
}
```

Only a rollout with valid source, setup, and executable evaluator contributes
to an agent ability boundary. Pending proposals count toward planned exposure,
not evaluated ability.

For `feasibility_repair`, `source_task_status` remains `infeasible` for lineage
audit, while `evolved_task_status` must be `feasible`. Boundary eligibility is
then determined from the repaired task's setup, executable evaluator, and
rollout, never from the original infeasible score.

## Consistency

- The profile embedded in `evolved_task.json` must deep-equal the standalone
  `capability_profile.json`.
- `task_card.json` uses schema `diagnostic_task_card.v2` and must copy
  `software_profile`, `feature_profile`, `action_profile`, validity, capability
  scores, and evidence quality exactly.
- Candidate and selection scores use a 0-5 scale. Record
  `selection_scores.score_scale: "0-5"`.
- Store the selected candidate string at
  `diagnostic_design.selected_candidate_id`. `selection_scores` is a closed
  score map: apart from `score_scale`, every value must be numeric in the 0-5
  range. Never place `candidate_id` or `selected_candidate_id` inside it.
