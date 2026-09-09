# Phase 2A.2 editorial debug report

Development only. These scenarios, publishers, and URLs are fictional, not current news. Utility, consequence labels, and duration estimates are human-authored test inputs, not inferred facts or generated summaries.

Clock: 2026-09-06T06:00:00+00:00. Reader location: Kosovo.
Budget: 12:00. Used: 12:00. Absolute ceiling: 12:36.
22 source reports → 20 stories → 6 edition items.

Interests (1/2/3): bci=3, embedded_systems=3, formula_1=2, prosthetics=3, robotics=3, science=2, technology=3, world=2
Preferred sources: hardware-notes, lab-notes
Nearby-region labels: Balkans
Declared tools: none

## Admission and standalone ranking

Admission precedes ranking; freshness and favorites cannot buy admission. Global scope alone is not evidence of broader consequences. Context-only admission is conditional on its related story being selected. Standalone rank is not reading order.

Topic relevance = interest level × matched-topic specificity. Base = 4×importance + 2×topic relevance + 3×utility + 2×geography + freshness + favorite + confidence. See PHASE_2A_2.md for calibrated admission and marginal assembly policy.

| Rank | Story | Importance | Matched interest | Level | Specificity | Topic relevance | Reader utility | Geography | Favorite | Freshness | Confidence | Base | Public priority | Admission / reason |
|---:|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| 1 | kosovo-water | 3 | world | 2 | 1 | 2 | 3 | 3 | 0 | 2 | 3 | 36 | yes | important |
| 2 | california-earthquake | 3 | world | 2 | 1 | 2 | 0 | 0 | 0 | 2 | 3 | 21 | yes | important |
| 3 | robotics-grip | 2 | embedded_systems | 3 | 3 | 9 | 3 | 0 | 1 | 2 | 3 | 41 | no | reader-relevant |
| 4 | prosthetic-feedback | 2 | bci | 3 | 3 | 9 | 2 | 0 | 1 | 2 | 3 | 38 | no | reader-relevant |
| 5 | bci-wireless | 2 | bci | 3 | 3 | 9 | 3 | 0 | 0 | 1 | 2 | 38 | no | reader-relevant |
| 6 | open-chip | 2 | embedded_systems | 3 | 3 | 9 | 2 | 0 | 1 | 1 | 3 | 37 | no | reader-relevant |
| 7 | robotics-deep-read | 1 | embedded_systems | 3 | 3 | 9 | 3 | 0 | 0 | 1 | 3 | 35 | no | reader-relevant |
| 8 | f1-safety | 2 | formula_1 | 2 | 3 | 6 | 2 | 0 | 0 | 2 | 3 | 31 | no | reader-relevant |
| 9 | balkan-rail | 2 | world | 2 | 1 | 2 | 2 | 2 | 0 | 1 | 3 | 26 | no | important |
| 10 | science-battery | 2 | technology | 3 | 1 | 3 | 1 | 0 | 0 | 1 | 3 | 21 | no | important |
| 11 | trade-agreement | 2 | world | 2 | 1 | 2 | 0 | 0 | 0 | 1 | 3 | 16 | no | important |
| 12 | old-robotics | 2 | robotics | 3 | 3 | 9 | 3 | 0 | 1 | 0 | 3 | 39 | no | rejected: outside the 24-hour candidate window |
| 13 | future-launch | 2 | embedded_systems | 3 | 3 | 9 | 2 | 0 | 1 | 0 | 3 | 36 | no | rejected: future-dated event |
| 14 | robotics-rumor | 2 | robotics | 3 | 3 | 9 | 0 | 0 | 0 | 2 | 0 | 28 | no | rejected: insufficient source confidence (requires 2 or 3) |
| 15 | tech-security | 2 | technology | 3 | 1 | 3 | 0 | 0 | 0 | 2 | 3 | 19 | no | rejected: no material importance, reader utility/relevance, or edition context |
| 16 | galaxy-photo | 1 | science | 2 | 1 | 2 | 1 | 0 | 0 | 2 | 3 | 16 | no | rejected: no material importance, reader utility/relevance, or edition context |
| 17 | kosovo-festival | 0 | none | 0 | 0 | 0 | 1 | 3 | 0 | 2 | 3 | 14 | no | rejected: no material importance, reader utility/relevance, or edition context |
| 18 | favorite-merch | 0 | technology | 3 | 1 | 3 | 0 | 0 | 1 | 2 | 3 | 12 | no | rejected: no material importance, reader utility/relevance, or edition context |
| 19 | california-training | 1 | none | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 3 | 9 | no | rejected: distant local event without broader consequences or direct utility |
| 20 | school-sports | 0 | none | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 3 | 5 | no | rejected: distant local event without broader consequences or direct utility |

## Marginal decisions

Selected rows show their last successful addition/depth upgrade at that moment. Rejected rows show the hypothetical least-cost entry against the final edition, even when inadmissible; a hypothetical margin cannot override admission. Gross + saturation + diversity + context − time cost = marginal value. Time cost is a budget-scaled score-unit penalty, not additional reading seconds.

| Story | Family | Evaluated depth | Extra seconds | Gross | Saturation | Diversity | Context | Time cost | Marginal value | Outcome / reason |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| kosovo-water | public_health | standard | 60 | 144 | 0 | 0 | 0 | 10 | 134 | SELECTED standard; substantive public priority; later depth competes normally |
| california-earthquake | world | brief | 120 | 126 | 0 | 30 | 0 | 21 | 135 | SELECTED brief; substantive public priority; later depth competes normally |
| robotics-grip | engineering | standard | 150 | 410 | 0 | 30 | 0 | 26 | 414 | SELECTED standard; useful marginal contribution within budget/tolerance |
| prosthetic-feedback | engineering | standard | 180 | 380 | -190 | 10 | 0 | 32 | 168 | REJECTED: remaining treatments exceed the target plus bounded tolerance |
| bci-wireless | engineering | standard | 180 | 380 | -190 | 10 | 0 | 32 | 168 | REJECTED: remaining treatments exceed the target plus bounded tolerance |
| open-chip | engineering | standard | 150 | 370 | -185 | 0 | 0 | 26 | 159 | REJECTED: remaining treatments exceed the target plus bounded tolerance |
| robotics-deep-read | engineering | deep | 600 | 420 | -210 | 0 | 0 | 106 | 104 | REJECTED: remaining treatments exceed the target plus bounded tolerance |
| f1-safety | sport | brief | 60 | 186 | 0 | 30 | 0 | 10 | 206 | SELECTED brief; useful marginal contribution within budget/tolerance |
| balkan-rail | mobility | brief | 90 | 156 | 0 | 30 | 0 | 16 | 170 | SELECTED brief; useful marginal contribution within budget/tolerance |
| science-battery | science | standard | 150 | 210 | 0 | 30 | 0 | 26 | 214 | SELECTED standard; useful marginal contribution within budget/tolerance |
| trade-agreement | world | brief | 90 | 96 | -48 | 0 | 0 | 16 | 32 | REJECTED: insufficient marginal contribution at the remaining-budget quality floor; no padding |
| old-robotics | engineering | standard | 150 | 390 | -195 | 0 | 0 | 26 | 169 | REJECTED: outside the 24-hour candidate window |
| future-launch | engineering | standard | 150 | 360 | -180 | 0 | 0 | 26 | 154 | REJECTED: future-dated event |
| robotics-rumor | engineering | brief | 60 | 168 | -84 | 0 | 0 | 10 | 74 | REJECTED: insufficient source confidence (requires 2 or 3) |
| tech-security | technology | brief | 90 | 114 | 0 | 30 | 0 | 16 | 128 | REJECTED: no material importance, reader utility/relevance, or edition context |
| galaxy-photo | science | brief | 60 | 96 | -48 | 0 | 0 | 10 | 38 | REJECTED: no material importance, reader utility/relevance, or edition context |
| kosovo-festival | leisure | brief | 30 | 84 | 0 | 30 | 0 | 5 | 109 | REJECTED: no material importance, reader utility/relevance, or edition context |
| favorite-merch | technology | brief | 30 | 72 | 0 | 30 | 0 | 5 | 97 | REJECTED: no material importance, reader utility/relevance, or edition context |
| california-training | local_services | brief | 60 | 54 | 0 | 30 | 0 | 10 | 74 | REJECTED: distant local event without broader consequences or direct utility |
| school-sports | school_sports | brief | 30 | 30 | 0 | 30 | 0 | 5 | 55 | REJECTED: distant local event without broader consequences or direct utility |

## Selected reading order

| Order | Story | Section | Depth | Reading time | Cumulative time |
|---:|---|---|---|---:|---:|
| 1 | Kosovo issues drinking-water restrictions after contamination testing | public_health | standard | 2:30 | 2:30 |
| 2 | Major California earthquake disrupts ports and draws international rescue aid | disaster_response | brief | 2:00 | 4:30 |
| 3 | Open tactile gripper controller improves slip recovery in a reproducible test | robotics | standard | 2:30 | 7:00 |
| 4 | Replicated battery result improves cycle life at a cost in energy density | science | standard | 2:30 | 9:30 |
| 5 | Formula 1 confirms a safety-rule change ahead of the next race | formula_1 | brief | 1:00 | 10:30 |
| 6 | Balkan rail operators agree to restore a cross-border passenger link | transportation | brief | 1:30 | 12:00 |

## Assembly trace

New stories start at their least-cost supplied responsible treatment. Upgrades then compete with additions. No evictions, exact-fill objective, or category quotas.

| Step | Story | Action | Depth | Extra seconds | Marginal value | Used |
|---:|---|---|---|---:|---:|---:|
| 1 | kosovo-water | add | brief | 90 | 230 | 1:30 |
| 2 | california-earthquake | add | brief | 120 | 135 | 3:30 |
| 3 | robotics-grip | add | standard | 150 | 414 | 6:00 |
| 4 | science-battery | add | standard | 150 | 214 | 8:30 |
| 5 | f1-safety | add | brief | 60 | 206 | 9:30 |
| 6 | balkan-rail | add | brief | 90 | 170 | 11:00 |
| 7 | kosovo-water | deepen | standard | 60 | 134 | 12:00 |

## Source and annotation audit

Equal explicit event IDs merge reports; there is no semantic clustering. Duplicate reports neither multiply votes/confidence nor reset event age. The first topic defines the composition family.

- `balkan-rail`: sources=regional-desk; topics=transportation, world; locations=Balkans; scope=regional; event time=2026-09-05T22:00:00+00:00; redundant reports suppressed=0.
  Scenario: The agreement changes regional travel options, but the start date and connections still need explanation.
  Broader consequences: none. Utility level: 2; kinds=(); applicable topics=('transportation',), locations=('Balkans',), tools=(); context for=().
  Available treatments (seconds): brief=90, standard=150

- `bci-wireless`: sources=neuro-methods; topics=bci, embedded_systems; locations=none; scope=global; event time=2026-09-05T21:00:00+00:00; redundant reports suppressed=0.
  Scenario: A preprint provides methods and data for a power-efficient decoder; independent replication remains pending.
  Broader consequences: none. Utility level: 3; kinds=(); applicable topics=('bci', 'embedded_systems'), locations=(), tools=(); context for=().
  Available treatments (seconds): standard=180, deep=300

- `california-earthquake`: sources=global-desk, world-wire; topics=disaster_response; locations=California; scope=global; event time=2026-09-06T04:00:00+00:00; redundant reports suppressed=1.
  Scenario: A severe earthquake disrupts Pacific supply routes; international rescue teams mobilize. The human impact and wider consequences warrant attention abroad.
  Broader consequences: cross_border, geopolitical_economic. Utility level: 0; kinds=(); applicable topics=(), locations=(), tools=(); context for=().
  Available treatments (seconds): brief=120, standard=210, deep=330

- `california-training`: sources=space-agency-news; topics=local_services; locations=California; scope=local; event time=2026-09-06T04:00:00+00:00; redundant reports suppressed=0.
  Scenario: A successful local training exercise has no new safety finding or practical implications for readers in Kosovo.
  Broader consequences: none. Utility level: 1; kinds=(); applicable topics=(), locations=('California',), tools=(); context for=().
  Available treatments (seconds): brief=60, standard=120

- `f1-safety`: sources=motorsport-desk; topics=formula_1; locations=none; scope=global; event time=2026-09-06T05:00:00+00:00; redundant reports suppressed=0.
  Scenario: A confirmed technical directive changes how teams must demonstrate compliance. A brief can explain the practical effect without race speculation.
  Broader consequences: none. Utility level: 2; kinds=(); applicable topics=('formula_1',), locations=(), tools=(); context for=().
  Available treatments (seconds): brief=60, standard=120

- `favorite-merch`: sources=hardware-notes; topics=technology; locations=none; scope=global; event time=2026-09-06T05:00:00+00:00; redundant reports suppressed=0.
  Scenario: A favorite source posts a merchandising update tagged as technology. Affinity to that publisher should not guarantee space.
  Broader consequences: none. Utility level: 0; kinds=(); applicable topics=(), locations=(), tools=(); context for=().
  Available treatments (seconds): brief=30

- `future-launch`: sources=hardware-notes; topics=embedded_systems; locations=none; scope=global; event time=2026-09-07T06:00:00+00:00; redundant reports suppressed=0.
  Scenario: The candidate timestamp lies after the experiment clock and must not enter this issue.
  Broader consequences: none. Utility level: 2; kinds=(); applicable topics=('embedded_systems',), locations=(), tools=(); context for=().
  Available treatments (seconds): standard=150

- `galaxy-photo`: sources=sky-desk; topics=science; locations=none; scope=global; event time=2026-09-06T01:00:00+00:00; redundant reports suppressed=0.
  Scenario: The image is attractive and scientifically interesting, but this release announces no new finding.
  Broader consequences: none. Utility level: 1; kinds=(); applicable topics=('science',), locations=(), tools=(); context for=().
  Available treatments (seconds): brief=60, standard=90

- `kosovo-festival`: sources=community-board; topics=leisure; locations=Kosovo; scope=local; event time=2026-09-06T04:00:00+00:00; redundant reports suppressed=0.
  Scenario: A nearby leisure event has geographic relevance but little public morning-briefing importance.
  Broader consequences: none. Utility level: 1; kinds=(); applicable topics=(), locations=('Kosovo',), tools=(); context for=().
  Available treatments (seconds): brief=30

- `kosovo-water`: sources=kosovo-public-desk; topics=public_health; locations=Kosovo; scope=regional; event time=2026-09-06T03:00:00+00:00; redundant reports suppressed=0.
  Scenario: Confirmed testing affects several municipalities. Residents need the locations, duration, and practical precautions.
  Broader consequences: none. Utility level: 3; kinds=(); applicable topics=(), locations=('Kosovo',), tools=(); context for=().
  Available treatments (seconds): brief=90, standard=150

- `old-robotics`: sources=lab-notes; topics=robotics; locations=none; scope=global; event time=2026-09-03T05:00:00+00:00; redundant reports suppressed=0.
  Scenario: An interesting benchmark has resurfaced without a substantive update. It is outside this morning's selection window.
  Broader consequences: none. Utility level: 3; kinds=(); applicable topics=('robotics',), locations=(), tools=(); context for=().
  Available treatments (seconds): standard=150, deep=240

- `open-chip`: sources=hardware-notes; topics=embedded_systems, technology; locations=none; scope=global; event time=2026-09-05T20:00:00+00:00; redundant reports suppressed=0.
  Scenario: The release includes hardware measurements and toolchain changes relevant to battery-powered control projects.
  Broader consequences: none. Utility level: 2; kinds=(); applicable topics=('embedded_systems',), locations=(), tools=(); context for=().
  Available treatments (seconds): standard=150, deep=240

- `prosthetic-feedback`: sources=medical-desk, lab-notes; topics=prosthetics, bci, science; locations=none; scope=global; event time=2026-09-06T01:00:00+00:00; redundant reports suppressed=1.
  Scenario: Two reports cover the same small trial. A careful account includes participant count, measured tasks, limitations, and the distinction between a trial and routine clinical availability.
  Broader consequences: none. Utility level: 2; kinds=(); applicable topics=('prosthetics', 'bci'), locations=(), tools=(); context for=().
  Available treatments (seconds): standard=180, deep=270

- `robotics-deep-read`: sources=control-journal; topics=robotics, embedded_systems; locations=none; scope=global; event time=2026-09-05T19:00:00+00:00; redundant reports suppressed=0.
  Scenario: A valuable technical explanation needs an uninterrupted long read; no responsible abridged option is supplied for this fixture.
  Broader consequences: none. Utility level: 3; kinds=(); applicable topics=('robotics', 'embedded_systems'), locations=(), tools=(); context for=().
  Available treatments (seconds): deep=600

- `robotics-grip`: sources=lab-notes; topics=robotics, embedded_systems, technology; locations=none; scope=global; event time=2026-09-06T02:00:00+00:00; redundant reports suppressed=0.
  Scenario: A published controller and dataset show repeatable slip recovery. The useful read explains the control loop, limitations, and replication requirements.
  Broader consequences: none. Utility level: 3; kinds=(); applicable topics=('robotics', 'embedded_systems'), locations=(), tools=(); context for=().
  Available treatments (seconds): standard=150, deep=240

- `robotics-rumor`: sources=rumor-board; topics=robotics; locations=none; scope=global; event time=2026-09-06T05:30:00+00:00; redundant reports suppressed=0.
  Scenario: The claim matches a strong interest but provides no methods, data, or attributable demonstration.
  Broader consequences: none. Utility level: 0; kinds=(); applicable topics=(), locations=(), tools=(); context for=().
  Available treatments (seconds): brief=60, standard=120

- `school-sports`: sources=county-paper; topics=school_sports; locations=California; scope=local; event time=2026-09-06T03:00:00+00:00; redundant reports suppressed=0.
  Scenario: A local sports result has no Formula 1 or Kosovo relevance and no wider consequences.
  Broader consequences: none. Utility level: 0; kinds=(); applicable topics=(), locations=(), tools=(); context for=().
  Available treatments (seconds): brief=30

- `science-battery`: sources=science-desk; topics=science, technology; locations=none; scope=global; event time=2026-09-05T18:00:00+00:00; redundant reports suppressed=0.
  Scenario: Two independent labs reproduce the result. Understanding the tradeoff matters more than the headline percentage.
  Broader consequences: major_science_technology. Utility level: 2; kinds=(); applicable topics=('science',), locations=(), tools=(); context for=().
  Available treatments (seconds): standard=150, deep=270

- `tech-security`: sources=security-desk; topics=software_security, technology; locations=Silicon Valley; scope=global; event time=2026-09-06T04:30:00+00:00; redundant reports suppressed=0.
  Scenario: An official advisory gives affected versions and mitigation steps. A concise read covers who is affected and what changes.
  Broader consequences: none. Utility level: 3; kinds=(); applicable topics=('software_security',), locations=(), tools=('developer-tool',); context for=().
  Available treatments (seconds): brief=90, standard=120

- `trade-agreement`: sources=world-wire; topics=world; locations=none; scope=global; event time=2026-09-05T23:00:00+00:00; redundant reports suppressed=0.
  Scenario: The agreement may affect manufacturing costs across borders, with implementation staged over several years.
  Broader consequences: cross_border, geopolitical_economic. Utility level: 0; kinds=(); applicable topics=(), locations=(), tools=(); context for=().
  Available treatments (seconds): brief=90, standard=180, deep=270


The live publication pipeline and EPUB contain none of this profile, scoring, or debug report.
