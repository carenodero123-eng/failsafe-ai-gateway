"""Start-here pages: project overview (with the video) and how it works."""

from __future__ import annotations

import streamlit as st

from dashboard import ui
from dashboard.video_player import PROJECT_VIDEO, render_video_player

ARCHITECTURE_DOT = """
digraph G {
  rankdir=LR; bgcolor="transparent"; pad=0.3; nodesep=0.35; ranksep=0.7;
  node [shape=box style="rounded,filled" fontname="Helvetica" fontsize=12
        color="#CBD5E1" fillcolor="#FFFFFF" fontcolor="#1F2937" penwidth=2];
  edge [color="#64748B" fontname="Helvetica" fontsize=10 fontcolor="#475569" penwidth=1.4];

  subgraph cluster_apps { label="Consumers (they have the business purpose)"; fontcolor="#2563EB";
    color="#93C5FD"; style="rounded,dashed,filled"; fillcolor="#EFF6FF"; fontname="Helvetica";
    app1 [label="IT Help Desk app\\n(built, port 8502)" color="#EA580C" fillcolor="#FFF7ED"];
    app2 [label="Help-desk assistant\\n(possible)" color="#2563EB"];
    app3 [label="Any future\\ndepartment app" color="#2563EB"]; }

  subgraph cluster_adapter { label="FailSafe AI Gateway (this project: the middleware)"; fontcolor="#7C3AED";
    color="#7C3AED"; style="rounded,filled"; fillcolor="#F5F3FF"; fontname="Helvetica bold";
    api [label="One HTTP API\\n/generate · /helpdesk" color="#7C3AED"];
    guards [label="Guards\\nauth · rate limit · budget" color="#DB2777"];
    route [label="Reliability\\ntimeout · retry · circuit\\nfallback" color="#EA580C"];
    log [label="Request log · metrics\\n(no prompts, no secrets)" color="#0D9488"];
    api -> guards -> route; route -> log [style=dashed]; }

  subgraph cluster_prov { label="AI providers (they have the models)"; fontcolor="#0D9488";
    color="#5EEAD4"; style="rounded,dashed,filled"; fillcolor="#F0FDFA"; fontname="Helvetica";
    live [label="Live provider\\n(OpenAI-compatible, e.g. Groq)" color="#7C3AED"];
    fake [label="Local fake\\n(deterministic, offline)" color="#2563EB"];
    rules [label="Deterministic\\nrule-based fallback" color="#16A34A"]; }

  app1 -> api; app2 -> api; app3 -> api;
  route -> live; route -> fake; route -> rules;
  dash [label="This dashboard\\n(operator console)" color="#D97706" fillcolor="#FFFBEB"];
  dash -> api [label="admin API" style=dashed];
}
"""

BUILDING_BLOCKS = [
    ("Fake provider", "An offline stand-in for an AI model: free, instant and repeatable, "
     "so everything can be tested without the internet.", "blue"),
    ("Live provider", "A real AI model (Groq) behind exactly the same interface. Swapping "
     "between them is a setting, not a code change.", "violet"),
    ("Timeouts", "Every call has a deadline, so a provider that hangs can never freeze "
     "the application.", "orange"),
    ("Retries", "Temporary failures are tried again a few times, waiting a little longer "
     "each time, then the gateway moves on.", "teal"),
    ("Budget limit", "Cost is reserved before each call and checked against per-request, "
     "daily and monthly limits, so spending cannot run away.", "pink"),
    ("Deterministic fallback", "If the AI fails or answers nonsense, rule-based logic still "
     "produces a result and clearly says it did.", "green"),
]


BRIEF_COVERAGE = [
    {
        "Module": "M4",
        "Part of the brief": "Use AI without being tied to one provider",
        "How the project meets it": "Applications call one adapter interface; providers plug in "
        "behind it and are chosen by configuration.",
        "See it in the dashboard": "Monitor → Providers; Test lab → Playground",
    },
    {
        "Module": "M4",
        "Part of the brief": "A local fake and one live provider",
        "How the project meets it": "An offline deterministic provider, and an OpenAI-compatible "
        "provider used with Groq.",
        "See it in the dashboard": "Test lab → Feature tests (cards 1 and 2)",
    },
    {
        "Module": "M4",
        "Part of the brief": "Timeouts and retries",
        "How the project meets it": "A deadline on every attempt; temporary errors retried a "
        "limited number of times with growing waits; a circuit breaker stops "
        "calling a provider that keeps failing.",
        "See it in the dashboard": "Test lab → Feature tests (cards 3 and 4)",
    },
    {
        "Module": "M4",
        "Part of the brief": "A budget limit",
        "How the project meets it": "Cost is reserved before each call against per-request, "
        "daily and monthly limits; over-limit requests get HTTP 402 and cost nothing.",
        "See it in the dashboard": "Test lab → Feature tests (card 5)",
    },
    {
        "Module": "M4",
        "Part of the brief": "A deterministic fallback",
        "How the project meets it": "Rule-based logic answers when the AI fails or its output "
        "is unusable, and the response says so.",
        "See it in the dashboard": "Test lab → Feature tests (card 6)",
    },
    {
        "Module": "M4",
        "Part of the brief": "A request log that never stores secrets",
        "How the project meets it": "One database row of timing, cost and outcome per request; "
        "no prompts, answers, message text or keys are kept.",
        "See it in the dashboard": "Data → Stored data (Excel export)",
    },
    {
        "Module": "M4",
        "Part of the brief": "One AI task through the gateway",
        "How the project meets it": "IT help-desk messages turned into fixed, validated ticket fields.",
        "See it in the dashboard": "Test lab → Playground → Help-desk message",
    },
    {
        "Module": "M4 · M5",
        "Part of the brief": "Fault injection: timeout, bad JSON, rate limit, model change",
        "How the project meets it": "Tests break the provider on purpose and check the gateway "
        "recovers; a model change triggers the regression checks.",
        "See it in the dashboard": "Test lab → Failure scenarios",
    },
    {
        "Module": "M5",
        "Part of the brief": "Regression suite rerun after a model version change",
        "How the project meets it": "Saved “golden” answers are compared again; the GitHub "
        "quality gate blocks the change if anything differs.",
        "See it in the dashboard": "Test lab → Test suites → Regression / CI quality gate",
    },
    {
        "Module": "M6",
        "Part of the brief": "P50 and P95 latency",
        "How the project meets it": "Calculated from the request log for any time window.",
        "See it in the dashboard": "Monitor → Live monitor; Test lab → Load test",
    },
    {
        "Module": "M6",
        "Part of the brief": "Cost per accepted result",
        "How the project meets it": "Total spend, including retries and rejected answers, "
        "divided by the results that passed validation.",
        "See it in the dashboard": "Monitor → Live monitor",
    },
]


def render_project_overview() -> None:
    ui.hero(
        "Start here",
        "FailSafe AI Gateway: project overview",
        "What the project is, why it is needed, how it works and how it is "
        "proven, explained in plain words. The animation at the bottom tells the "
        "same story in 100 seconds.",
    )

    st.markdown("### In one sentence")
    ui.card(
        "A safety layer between applications and AI services",
        "The FailSafe AI Gateway sits between the department’s applications and the AI "
        "companies they use. The applications keep working, stay within budget "
        "and get answers in a checked format, whichever AI service is behind it, "
        "and even when that service fails.",
        accent="violet",
    )

    st.markdown("### Why it is needed")
    columns = st.columns(4)
    problems = [
        ("AI services go down", "If an app calls one AI company directly and that "
         "company is slow or offline, the app breaks with it.", "coral"),
        ("Switching is painful", "Each AI company has its own request format and "
         "errors, so changing company means rewriting the apps.", "orange"),
        ("Costs creep up", "Retries and bad answers still cost money, and nobody "
         "sees the real cost per useful answer.", "amber"),
        ("Quality can drift", "When a company updates its model, answers can "
         "quietly get worse without anyone noticing.", "pink"),
    ]
    for column, (title, body, accent) in zip(columns, problems, strict=True):
        with column:
            ui.card(title, body, accent=accent)

    st.markdown("### What the gateway does with every request")
    st.write(
        "Applications never talk to an AI company directly. They send their "
        "request to the gateway, and the gateway takes care of everything that "
        "can go wrong on the way:"
    )
    ui.flow(
        [
            "App sends request",
            "Who is calling? (key & rate limit)",
            "Reserve the cost",
            "Call the provider with a deadline",
            "Retry if it was temporary",
            "Fallback if it keeps failing",
            "Check the answer’s format",
            "Log it and reply",
        ]
    )

    st.markdown("### The six building blocks")
    columns = st.columns(3)
    for index, (title, body, accent) in enumerate(BUILDING_BLOCKS):
        with columns[index % 3]:
            ui.card(title, body, accent=accent)
            st.write("")
    st.page_link(
        "screens/features.py",
        label="Test all six live in Test lab → Feature tests",
        icon=":material/play_circle:",
    )

    st.markdown("### The real task it performs")
    st.write(
        "To prove the gateway on something real, it performs one AI task: reading an "
        "IT help-desk message, written by a member of staff in plain words, and "
        "turning it into the fixed fields a support ticket needs: category, "
        "priority, affected system, a one-line summary and a suggested first step. "
        "If the AI’s answer is broken or the AI is down, simple rules fill in what "
        "they can tell for certain, and anything unknown stays empty instead of "
        "being invented."
    )
    left, right = st.columns(2)
    with left:
        ui.card(
            "Message as a member of staff writes it",
            "Hi IT, I'm locked out of my account after the password reset and can't "
            "log in. I have a payroll deadline today, please help asap.",
            accent="blue",
        )
    with right:
        ui.card(
            "What the gateway returns",
            "A checked, fixed set of fields that any application can rely on.",
            accent="green",
            labels=[
                ("category", "account access"),
                ("priority", "high (one person cannot work, deadline today)"),
                ("affected system", "Payroll system"),
                ("summary", "User locked out after a password reset"),
                ("suggested action", "Verify identity, then unlock the account"),
            ],
        )

    st.markdown("### How it is proven to work")
    row = st.columns(4)
    row[0].metric("Automated tests", "350+", border=True)
    row[1].metric("Fault-injection cases", "31", border=True)
    row[2].metric("Regression checks", "26", border=True)
    row[3].metric("Live API checks", "15", border=True)
    st.write(
        "Every change is checked on GitHub by the same quality gate you can run "
        "from **Test lab → Test suites**. Failures are injected on purpose "
        "(timeouts, rate limits, broken JSON…) to prove the gateway recovers, "
        "and saved “golden” answers are re-checked whenever the AI model "
        "version changes."
    )

    st.markdown("### How the brief is covered")
    st.write(
        "Each part of the brief, what the project does about it, and where to "
        "see it working in this dashboard."
    )
    st.dataframe(
        BRIEF_COVERAGE,
        hide_index=True,
        width="stretch",
        column_config={
            "Part of the brief": st.column_config.TextColumn(width="medium"),
            "How the project meets it": st.column_config.TextColumn(width="large"),
            "See it in the dashboard": st.column_config.TextColumn(width="medium"),
        },
    )

    st.markdown("### Where it fits")
    st.write(
        "The gateway is **middleware**: it has no end users of its own and no AI "
        "of its own. It only becomes useful when an application sits on one side "
        "and an AI provider on the other. That is why it is a layer *between* "
        "them, not an application in its own right."
    )
    st.page_link(
        "screens/how_it_works.py",
        label="See the architecture diagram and the full argument",
        icon=":material/account_tree:",
    )

    st.markdown("### An application built on it: IT Help Desk")
    st.write(
        "To show the difference, the project also includes a small, separate "
        "application: the **IT Help Desk**. Office staff describe their IT problem in "
        "plain words, and the Help Desk asks this gateway to turn each message into a "
        "structured ticket. The Help Desk owns the users, the tickets and its own "
        "database; the gateway only makes the AI part reliable. When the AI is down, "
        "the Help Desk still creates tickets through the gateway’s fallback."
    )
    st.link_button(
        "Open the IT Help Desk (port 8502)",
        "http://127.0.0.1:8502",
        icon=":material/build:",
    )
    st.caption("Started automatically by start-all.ps1 as window 5, or with .\\scripts\\servicedesk.ps1.")

    st.markdown("### Watch the animation")
    shown = render_video_player(
        PROJECT_VIDEO,
        title="FailSafe AI Gateway",
        subtitle="Project walkthrough",
    )
    if not shown:
        st.warning(
            "The project video was not found. Expected it at "
            f"dashboard/Assets/{PROJECT_VIDEO.name}."
        )
    else:
        st.caption(
            "Shortcuts (click the video first): Space play/pause · "
            "Left/Right skip 5 s · Up/Down volume · M mute · F fullscreen."
        )
    st.link_button("Open the project on GitHub", ui.GITHUB_URL, icon=":material/code:")


def render_how_it_works() -> None:
    ui.hero(
        "Start here",
        "How the FailSafe AI Gateway works",
        "A reliability layer that sits between department applications and AI "
        "providers. Applications call one stable API; the gateway decides which "
        "provider answers, protects every call, and records what happened.",
    )
    st.graphviz_chart(ARCHITECTURE_DOT, width="stretch")

    st.subheader("Why it sits in between, and is not an application on its own")
    columns = st.columns(3)
    with columns[0]:
        ui.card(
            "No end user of its own",
            "Nobody opens the gateway to get work done. Its users are other "
            "programs. Office staff use the IT Help Desk app; the Help Desk "
            "uses the gateway.",
            accent="violet",
        )
    with columns[1]:
        ui.card(
            "No intelligence of its own",
            "The gateway trains and hosts no model. Every answer comes from a "
            "provider behind it. Without a provider it can only fall back to "
            "rules; without a consumer, nothing ever calls it.",
            accent="blue",
        )
    with columns[2]:
        ui.card(
            "Its value is the boundary",
            "Swapping vendors, surviving outages, capping cost and proving "
            "quality only matter in the gap between an application and a "
            "provider. That gap is exactly where it lives.",
            accent="teal",
        )
    st.markdown(
        "In software-architecture terms it is **middleware**: an *adapter* (one "
        "interface over many vendor APIs), a *gateway* (one entry point that "
        "applies cross-cutting policies) and an *anti-corruption layer* "
        "(vendor formats and errors never leak into the applications). The one "
        "end-to-end feature, help-desk message summarisation, is included to prove "
        "the layer works on a real task, not to make it a product."
    )

    st.subheader("What happens to one request")
    ui.flow(
        [
            "App sends message",
            "Auth & rate limit",
            "Budget reserved",
            "Provider + timeout",
            "Retry / circuit",
            "Validate JSON",
            "Fallback if needed",
            "Logged & returned",
        ]
    )

    st.subheader("Project modules")
    columns = st.columns(3)
    with columns[0]:
        ui.card(
            "M4 · Adapter & reliability",
            "One provider interface, a local fake, timeouts, bounded retries, "
            "circuit breaker, budget and deterministic fallback.",
            accent="violet",
            labels=[("See it", "Test lab → Feature tests")],
        )
    with columns[1]:
        ui.card(
            "M5 · CI quality gate",
            "Fault-injection tests, golden regression baselines rerun on every "
            "model-version change, and a GitHub Actions gate that blocks merges.",
            accent="blue",
            labels=[("See it", "Test lab → Test suites → CI quality gate")],
        )
    with columns[2]:
        ui.card(
            "M6 · Cost & tail latency",
            "P50/P95 latency, cost per accepted result and a request log that "
            "never stores prompts or secrets.",
            accent="orange",
            labels=[("See it", "Monitor → Live monitor, and Data → Stored data")],
        )
    st.link_button("Open the project on GitHub", ui.GITHUB_URL, icon=":material/code:")
