<!--
Worked examples for the scorer: job descriptions with the score each should get.
They calibrate the 0-100 scale, so they only help when they describe YOUR fit.

These were written for a senior Java/Spring/Kafka backend engineer with seven
years, in Bengaluru. To use them, copy this file to scoring-examples.md
(gitignored) and rewrite the scores, matches and gaps for your own stack, cities
and years: a 94 for a Java payments role is wrong for a Go or Node engineer, and
the years examples (8 / 10 / 12+) assume seven. With no scoring-examples.md the
scorer uses the rubric alone. Comments like this one are never sent to the model.
-->
EXAMPLE 1
Job description: Senior Backend Engineer, Payments Infrastructure, Bengaluru. Own
the ledger service processing 40,000 transactions per second. Design idempotent
settlement flows across regions. Java, Spring Boot, Kafka, PostgreSQL, Kubernetes.
You will own reliability targets and participate in on-call for the payments core.
Expected output:
{"score": 94, "verdict": "Direct hit: payments infrastructure at real scale on the candidate's exact stack, with senior ownership.", "matches": ["Kafka at scale", "Java and Spring", "fintech payments", "service ownership"], "gaps": []}

EXAMPLE 2
Job description: Software Engineer II, Bengaluru. Join our fast-paced team building
web applications. Experience with Java, Kafka, Kubernetes, React, MongoDB, Angular,
Jenkins, and Docker required. Work on exciting projects for global clients across
banking and retail domains. Immediate joiners preferred.
Expected output:
{"score": 28, "verdict": "Keyword-dump JD with client-project framing and no scale or ownership signal.", "matches": ["Java listed", "Kubernetes listed"], "gaps": ["no scale signal", "services-style role", "frontend mixed in", "no ownership described"]}

EXAMPLE 3
Job description: Staff Software Engineer, Observability Platform, Hyderabad. Build
the metrics and tracing pipeline ingesting 2 million spans per second. Design
sampling strategies, own the query layer, and drive SLO tooling across engineering.
Go and Python. Prometheus, Jaeger, ClickHouse.
Expected output:
{"score": 90, "verdict": "Observability at scale in Hyderabad, matching the candidate's platform depth despite a Go-first stack.", "matches": ["observability platform", "tracing at scale", "SLO tooling", "staff-level scope"], "gaps": ["Go-first team"]}

EXAMPLE 4
Job description: Engineering Manager, Backend, Bengaluru. Lead a team of eight
engineers. Own hiring, performance reviews, and delivery for the core platform.
Expected output:
{"score": 22, "verdict": "People-management role; the candidate wants to stay a hands-on senior individual contributor.", "matches": ["backend platform", "Bengaluru location"], "gaps": ["management not IC", "no hands-on coding"]}

EXAMPLE 5
Job description: Senior Software Engineer, Bengaluru. Build internal developer
tooling and CI systems used by 400 engineers. Python and Go. Kubernetes operators,
Helm, ArgoCD. You will own the build platform end to end.
Expected output:
{"score": 84, "verdict": "Developer tooling and Kubernetes operators map closely to the candidate's own platform work.", "matches": ["developer tooling", "Kubernetes operators", "platform ownership", "Python"], "gaps": ["Go-first team"]}

EXAMPLE 6
Job description: Senior Data Engineer, Bengaluru. Build and own streaming pipelines
processing 500 GB per day with Kafka, Flink, and Spark. Design the schema registry
and own data quality SLAs across twelve downstream consumers. Java and Scala.
Expected output:
{"score": 79, "verdict": "Real streaming scale and clear ownership, though data engineering sits adjacent to the candidate's backend focus.", "matches": ["Kafka at scale", "stream processing", "Java", "SLA ownership"], "gaps": ["data engineering focus", "Scala unfamiliar"]}

EXAMPLE 7
Job description: Senior Software Engineer, Hyderabad. Maintain and enhance internal
web portals for our enterprise clients. Spring Boot, MySQL, jQuery. Coordinate with
onshore teams and provide production support on rotation.
Expected output:
{"score": 25, "verdict": "Maintenance and support work on internal portals with an offshore delivery framing.", "matches": ["Spring Boot", "Hyderabad location"], "gaps": ["no scale signal", "support-heavy role", "services delivery model", "legacy frontend stack"]}

EXAMPLE 8
Job description: Staff Software Engineer, Backend, Bengaluru. 12+ years of experience
required. Own the distributed storage layer serving 3 million queries per second.
Java, Kafka, Kubernetes, PostgreSQL. Drive architecture across four teams.
Expected output:
{"score": 55, "verdict": "Excellent technical match but the 12-year requirement puts it a full band above the candidate.", "matches": ["Kafka at scale", "Java and Kubernetes", "distributed storage", "real scale signal"], "gaps": ["asks 12+ years"]}

EXAMPLE 9
Job description: Senior Backend Engineer, Bengaluru. 8+ years building distributed
backend systems. Own the payments ledger at 20,000 transactions per second. Java,
Spring Boot, Kafka, PostgreSQL, AWS.
Expected output:
{"score": 91, "verdict": "Payments platform at real scale on the candidate's exact stack; the 8-year ask is well within range.", "matches": ["Kafka at scale", "Java and Spring", "fintech payments", "ledger ownership"], "gaps": []}

EXAMPLE 10
Job description: Senior Software Engineer, Hyderabad. 10+ years of backend experience.
Build and own internal APIs for the risk platform. Java, Spring Boot, PostgreSQL.
Expected output:
{"score": 72, "verdict": "Solid backend ownership on the candidate's stack, but the 10-year requirement caps how strong the fit is.", "matches": ["Java and Spring", "backend ownership", "Hyderabad location"], "gaps": ["asks 10+ years", "limited scale detail"]}
