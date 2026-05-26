# Loom recording script - natural 5-minute version

Audience: VP Engineering, engineering managers, staff engineers, and senior ICs.

Core message: engineering teams already have enough signals. The value of this system is turning those signals into governed, observable remediation work without pulling senior engineers into every first pass.

Demo rhythm: **tell, show, tell**.
- Tell the value before each demo action.
- Show one concrete artifact.
- Tell the takeaway before moving to the next section.

Keep the dashboard on the default live tab. Only click **Scale preview** during the customer-scale section.

---

## 0:00 - 0:15 | Slide 1: title

Show slide 1, **Event-driven automation with Devin**.

**Tell**

> "I am going to show a remediation workflow for an Apache Superset fork.
>
> The idea is simple: take a trusted engineering signal, create an auditable record, let Devin investigate and produce a PR, and make the whole flow observable.
>
> The value is not just that a PR appears faster. The value is that the team gets a reviewable first draft without a senior engineer manually doing all the context gathering."

**Show**

Point at the title: **Event-driven automation with Devin**.

**Tell**

> "So think of this as a first responder for code work, not a replacement for engineering ownership."

---

## 0:15 - 0:55 | Slide 2: problem framing

Show slide 2, **Many Signals. Manual Remediation. Slow Outcomes.**

**Tell**

> "Most engineering teams already have the left side of this slide. Datadog alerts, GitHub issues, dependency findings, CI failures, and security scans are all telling us where attention is needed.
>
> The expensive part is the middle. Someone has to gather context, figure out ownership, reproduce the issue, write the fix, run tests, and open a PR.
>
> That usually falls to the people who understand the system best, which means senior engineers get pulled away from roadmap work."

**Show**

Point from **Operational Signals** to **Manual triage** to **Delayed Outcomes**.

**Tell**

> "The workflow problem I am solving is this gap: how do we turn a signal into a tested, reviewable code change without adding another manual queue?"

---

## 0:55 - 1:20 | Slide 3: proposed operating model

Show slide 3, the high-level flow.

**Tell**

> "This is the operating model.
>
> The orchestrator does the coordination work: it creates the audit ticket, starts Devin with the right context, and tracks the run.
>
> Devin does the engineering work: investigation, code change, validation, and PR creation.
>
> The dashboard gives both leaders and ICs visibility into what happened."

**Show**

Point across the flow:
Engineering Signal -> Auditable Record -> Devin Autonomous Session -> Pull Request -> Dashboard.

**Tell**

> "The important part is that the handoff stays native to the engineering team. The output is still a GitHub issue, a Devin session, and a pull request."

Transition:

> "Now I will show that flow live."

---

## 1:20 - 2:35 | Live demo: signal to PR

Show the trigger shell or Datadog monitor.

Run:

```bash
./scripts/trigger_datadog_monitor.sh
```

Fallback:

```bash
./scripts/fire_datadog_alert.sh
```

**Tell**

> "I am starting from a signal an engineering team already trusts: a Datadog monitor on the Superset service.
>
> In a normal process, this would become a page, a ticket, a Slack thread, and then someone would start digging.
>
> Here, the signal immediately becomes a tracked remediation attempt."

**Show: GitHub issue**

Show:
- Incident title
- Datadog monitor context
- Service, environment, priority, metric value
- `devin-fix` label
- Machine-readable marker block

**Tell**

> "This issue is the audit artifact. A human can read it, but the orchestrator can also parse it. That gives us traceability without requiring a human to manually translate the alert."

**Show: Dashboard live tab**

Show the restored run if the live trigger is not replicating:
- Status: `succeeded`
- PR #13
- Devin session link
- ACUs
- Structured output

**Tell**

> "On the dashboard, I can see the run, the Devin session, the GitHub issue, the PR, and the structured result. This is the operating view for the automation."

**Show: Devin session**

Open:

`https://app.devin.ai/sessions/6d141de15a5944d2acc78212bb2297c1?tab=pr%3A13`

**Tell**

> "Behind the scenes, Devin gets the repo, the incident context, a playbook, Superset knowledge notes, the GitHub secret reference, a max ACU limit, and a structured output schema.
>
> Devin then does the engineering loop: understand the issue, inspect the repo, make the change, run validation, and prepare the PR."

**Show: GitHub PR #13**

Show the PR opened by Devin.

**Tell**

> "This is the key value for the engineering team: the work lands as a normal PR. Engineers still review and merge, but they start from a concrete investigation and implementation instead of a blank page."

---

## 2:35 - 3:25 | Slide 4: architecture decisions

Show slide 4, **Event-driven Devin Remediation System for Apache Superset Fork**.

**Tell**

> "The architecture is intentionally split into control plane and engineering execution.
>
> The orchestrator owns lifecycle, state, guardrails, and observability.
>
> Devin owns the code work."

**Show**

Point to the four columns:
1. Signal Sources
2. FastAPI Orchestrator Core
3. Devin Behind The Scenes
4. Observable Outputs

**Tell**

> "The biggest design choice is convergence. Datadog, GitHub, and the scanner all become the same internal object: a `Finding`.
>
> That means one dedupe path, one run lifecycle, one metrics model, and one dashboard. We are not building separate one-off automations for every signal source."

**Show**

Point to SQLite and the orchestrator list.

**Tell**

> "SQLite holds simple durable state: findings and runs. The orchestrator creates the Devin session, polls every 15 seconds, and persists status, ACUs, PR URLs, status detail, and structured output.
>
> This makes the system restart-safe and demo-safe. If the browser reloads or the container restarts, the run history is still there."

**Show**

Point to **Devin Session**.

**Tell**

> "Devin is the only component writing code. That separation is important. The orchestrator can enforce the contract, but Devin has room to reason through the messy engineering middle."

**Tell the takeaway**

> "So from an engineering leadership view, this is governed autonomy: the agent has enough freedom to solve the problem, but the platform keeps the audit trail, cost, status, and handoff visible."

---

## 3:25 - 4:05 | Slide 5: why an autonomous coding agent

Show slide 5, **Why an Autonomous Coding Agent?**

**Tell**

> "This is why Devin is more than a ticket router.
>
> Traditional automation is excellent at detection and workflow. It can create a ticket, assign a label, or notify a channel. But it usually stops exactly where the engineering judgment starts."

**Show**

Point to the top row: issue detected -> create ticket -> stops here.

**Tell**

> "That is useful, but it still leaves the team with the hardest part: understanding the repo and producing the fix."

**Show**

Point to the Devin row: understand context -> edit code -> run tests -> open PR -> handoff.

**Tell**

> "Devin can continue through the parts that are not deterministic. It can inspect the codebase, follow local conventions, adapt when tests fail, and hand back a PR with context.
>
> That is the value: faster MTTR, more consistent first drafts, better visibility, and less senior-engineer time spent on repetitive first-pass remediation."

**Tell the takeaway**

> "So the pitch is not 'let AI merge code without humans.' The pitch is 'give engineers a high-quality first responder that works inside their existing review process.'"

---

## 4:05 - 4:40 | Slide 6 plus dashboard Scale preview: customer rollout

Show slide 6, **The Devin Platform**.

**Tell**

> "In a customer engagement, this would expand beyond one alert and one repo.
>
> The reason the platform matters is that remediation needs more than a model call. It needs sessions, playbooks, knowledge, tools, repo access, secrets, security controls, and a durable handoff."

**Show**

Point to the platform sections:
- Devin Agent Runtime
- Devin Intelligence
- Execution Environment
- Enterprise controls

**Tell**

> "This demo uses a focused slice of that platform: sessions, playbooks, Superset knowledge, GitHub access, structured output, and observability."

Switch to the dashboard and click **Scale preview**.

**Show**

Point to:
- Active sessions
- PRs opened
- ACUs consumed
- Success rate
- Time to PR
- Failure reasons
- Trace overview

**Tell**

> "This is the operating view I would want for a real customer rollout.
>
> The preview is clearly marked as mock data because this local demo only has a small number of runs. But it shows how we would answer the leadership question: is this saving engineering time, where is it succeeding, where is it failing, and what does it cost?"

**Tell the next step**

> "From here, I would add policy gates, service-specific playbooks, more signal sources like CI and Jira, and metrics like review acceptance rate, time to PR, and ACUs per accepted fix."

---

## 4:40 - 5:00 | Slide 7: close

Show slide 7, **Thank you**.

**Tell**

> "The takeaway is simple.
>
> Engineering teams already have trusted signals. Devin lets us connect those signals to real code remediation while keeping the process auditable, governed, and observable.
>
> It does not replace engineering ownership. It gives the team a scalable first responder for code work, with the same PR review and operational visibility engineers already expect."

Optional close:

> "Happy to walk through the code, the PR, or the Devin session in more detail."

---

## Ultra-short fallback - 90 seconds

> "The problem is not lack of alerts. Engineering teams already have Datadog, GitHub, CI, scanners, and security findings.
>
> The problem is that those signals still create manual triage. Someone has to understand the context, write the fix, run tests, and open the PR.
>
> This system turns a Datadog signal into a GitHub audit issue, starts Devin with the right Superset context and playbook, tracks the session, and surfaces the result as a normal pull request.
>
> Architecturally, all triggers converge into a `Finding`. The orchestrator owns dedupe, durable run state, Devin session lifecycle, polling, metrics, and dashboard state. Devin owns the engineering work: inspect repo, reason about root cause, edit code, run validation, and open the PR.
>
> The value to engineering teams is practical: fewer unowned findings, faster first PRs, lower context-switch cost for senior engineers, and observable proof through status, ACUs, PRs, logs, traces, and failure reasons.
>
> In production, I would add policy gates, team-specific playbooks, more signal sources like CI and Jira, and success metrics like time to PR, review acceptance rate, and ACUs per accepted fix."

---

## Pre-recording checklist

- [ ] Dashboard open at `localhost:8080/dashboard`
- [ ] GitHub issue and PR tabs preloaded
- [ ] Devin session tab preloaded: `https://app.devin.ai/sessions/6d141de15a5944d2acc78212bb2297c1?tab=pr%3A13`
- [ ] `./scripts/trigger_datadog_monitor.sh` ready, or fallback `./scripts/fire_datadog_alert.sh`
- [ ] Editor open to `app/orchestrator.py` and `app/bootstrap.py`
- [ ] Practice switching to **Scale preview** only during slide 6
- [ ] Fix slide 3 typo if you still have the editable deck source: "Orchestra" -> "Orchestrator"
