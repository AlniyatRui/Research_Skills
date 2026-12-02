# Experiment and Code Change Preflight

[中文](../SKILL.md). Use the language the user requests, defaulting to the language they use.

## 1. Confirm the plan

- Start with read-only inspection of relevant code, configuration, launch commands, and existing experiment records. Answer questions and complete read-only reviews directly. Obtain user approval before writing files, running validation, or launching jobs.
- Briefly restate the objective, the functionality and related modules or settings to change, the experiments or checks to run, and the acceptance criteria. For comparisons, identify the baselines, the question the comparison should answer, and the main metrics. For a code-only change, state the scope and how to verify it.

## 2. Confirm permissions and work within scope

- In one confirmation request, list the proposed actions and scope of changes. The user can approve a subset. Proceed directly with actions already explicitly approved under the same plan. Keep actions pending when the reply is ambiguous or has yet to arrive.
- Work within the approved scope. Report the actual constraint when blocked. If the approved scope, implementation approach, or runtime settings need to change, pause the affected actions, explain the reason, proposed change, and impact, and wait for approval.

## 3. Check experimental comparisons

Use the comparison question and the actual experimental workflow to identify all conditions that could materially affect the conclusions. To isolate the effect of a design choice, hold the other conditions that can affect the conclusion fixed. To compare tuned methods, agree on the tuning budget and selection rule in advance, then confirm which settings may vary.

- **Conditions to control.** Identify the conditions that need to be aligned for this comparison and verify each one.
- **Method design differences.** Identify the design choices allowed to vary and explain how they relate to the comparison goal.
- **Effective settings.** Use a compact table to show the key settings, values for each method, status, and evidence location. For planned runs, trace the expected effective values through configuration, launch arguments, overrides, and defaults. For past runs, prefer the actual launch arguments, resolved configuration, or runtime logs. Mark each item as matching, different, or unverified. Mark the actual value as unverified when historical records are insufficient.
- **Differences and evidence gaps that affect conclusions.** When a key condition differs or cannot be verified, state which conclusions are affected and wait for the user to decide how to proceed. Obtain explicit approval before changing either method's settings to bring them into alignment.

## Examples (non-exhaustive)

Select and add checks according to the task at hand.

- **Actions and scope.** Actions can be approved separately, such as changing code or configuration, running local checks, running training or inference, or submitting a cluster job. If the user approves changes to one feature, refactoring, fixing, or optimizing other features requires separate approval. Switching approaches or running at a larger scale may also fall outside the original approval.
- **Reporting a limit and confirming an adjustment.** If the context window is too small, lowering `maxlength` in the config, overriding it on the command line, or adding truncation are examples of adjustments that require approval. If GPU memory is insufficient, report the limit and obtain approval before retrying with smaller runtime settings.
- **Training conditions.** Examples include data version and splits, starting model or checkpoint, learning rate and schedule, weight decay, effective batch size, and training steps or token budget.
- **Inference and evaluation conditions.** Examples include vLLM `temperature`, `top_p`, input truncation and input length limits, maximum generated tokens, `max_model_len`, evaluation data, and metric definitions.
- **Randomness.** Examples include the seed strategy, seed list, and repeat count in stages such as training, data ordering, and inference sampling.
- **Method design differences.** When comparing two context engineering strategies, each prompt may be part of the method design. The evaluation task, inputs, and generation budget are examples of conditions to check. When comparing RL and OPD, each loss function may be part of the method design.
- **Handling differences or evidence gaps.** The user may decide to align the settings and rerun, proceed with the stated limitations, or revise the comparison.
