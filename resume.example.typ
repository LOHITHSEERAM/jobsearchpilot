// ============================================================================
//  EXAMPLE MASTER resume: the structure pilot/resume.py parses, with made-up
//  content. Copy it OUTSIDE this repo as First_Last_Resume.typ (recruiters see
//  that file name on every PDF made from it), point PILOT_RESUME in .env at the
//  copy, and replace every line below the masthead with your own career.
//
//  Write it long: every bullet you can stand behind, with real numbers. pilot
//  cuts it to two pages per job or role type (pilot/fit.py) and only those cuts
//  are sent. Compile this file directly to read the whole thing.
//
//  pilot/resume.py requires, verbatim:
//    * the section heads  #section("Professional Summary" | "Technical Skills"
//      | "Work Experience")  in that order, then "Education" and "Projects"
//    * #job(company, title, dates, location) at the start of a line, dates as
//      "Mon YYYY - Mon YYYY" or "Mon YYYY - Present" with an ASCII hyphen
//    * a job's own bullets BEFORE its first #project(name, what-it-is) line;
//      after a #project line every bullet belongs to that project, and the
//      first is its lead (it carries the name inline in a sent resume)
//    * skill lines shaped  *Label:* a, b, c \
//    * bullets starting with "- ", optionally ending in #kind("ai" | "platform"
//      | "backend", ...): what the bullet is evidence of, which sets how much
//      of each kind a role's two pages carry
//    * #note(title, items...) anywhere: master-only, stripped before parsing
//  Everything above the first #section(...) is the "preamble" and is copied
//  verbatim into every tailored resume, so restyling here restyles all of
//  them. `uv run pytest tests/test_candidate.py` checks this file still parses,
//  compiles and passes the PDF contract.
// ============================================================================

#let ink     = rgb("#14181d")   // body text
#let accent  = rgb("#1f3a5f")   // headings, metrics
#let accent2 = rgb("#2f6f9e")   // job titles, links, markers
#let muted   = rgb("#5b6672")   // locations, descriptors
#let hair    = rgb("#d7dde5")   // rules
#let chipbg  = rgb("#eef3f8")   // date chips

#set page(
  paper: "us-letter",
  margin: (x: 0.58in, top: 0.5in, bottom: 0.5in),
  // NO header/footer on purpose. A running footer is drawn into the page content
  // stream, so PDF text extraction splices it INTO the body text: the previous
  // version injected "<name> · <title> 1 / 2" between two bullets,
  // mid-list. Parsers read that as resume content. Verified by
  // extracting the PDF with pypdf on 2026-11-22.
)

#set text(
  font: ("Avenir Next", "Helvetica Neue", "Helvetica", "Arial"),
  size: 9.5pt,
  fill: ink,
)
// justify + hyphenation split words across lines ("virtual environ-ments"), and the
// hyphen lands in the extracted text, so a keyword search for "environments" misses.
// Ragged right, no hyphenation: every word survives extraction whole.
// Spacing has a budget, not a free hand: the contract caps the resume at 2 pages.
// Page 1 was wall-to-wall while page 2 ran a third full, so ~0.65 of a page was
// spare and got spent here. If you add content later and the build fails on page
// count, take it back out of these four numbers before you cut a bullet.
#set par(justify: false, leading: 0.7em, spacing: 0.8em)
#set text(hyphenate: false)
#show link: set text(fill: accent2)
#show strong: it => text(fill: accent, weight: 700, it.body)

// The marker must be a real TEXT character. A drawn box() renders a pretty square
// but extracts as nothing, so the parser sees bullets as one run-on paragraph and
// cannot split achievements. Colour it instead of replacing it.
#set list(
  indent: 0.5pt,
  body-indent: 8pt,
  spacing: 0.8em,
  marker: text(fill: accent2, size: 9pt)[•],
)

// --- Section head: accent label, underlined, with a hairline running out ----
#let section(title) = {
  v(13pt, weak: true)
  block(sticky: true, breakable: false, grid(
    columns: (auto, 1fr),
    column-gutter: 9pt,
    align: bottom,
    // tracking stays <= 0.8pt on purpose: wider letter-spacing makes PDF text
    // extractors emit "W O R K  E X P E R I E N C E", and ATS segment a resume
    // by matching these section names. See the note at the top of the file.
    block(inset: (bottom: 3pt), stroke: (bottom: 1.6pt + accent),
      text(size: 10pt, weight: 700, tracking: 0.8pt, fill: accent, upper(title))),
    block(inset: (bottom: 3pt), stroke: (bottom: 0.6pt + hair), width: 100%, []),
  ))
  v(7pt, weak: true)
}

// --- Employer -------------------------------------------------------------
// ONE flowed line carrying company + title + dates + location, separated by
// ASCII pipes. It used to be a 2x2 grid with a right-aligned date chip, which
// extracts as TWO header-shaped lines per employer (and, in pypdf layout mode,
// as ~110 spaces of padding). Parsers segment EXPERIENCE on lines like that,
// so each job was costing two phantom entries. Keep this on one line.
#let sep = text(fill: hair, weight: 400)[ | ]

#let job(company, title, dates, location) = {
  v(12pt, weak: true)
  block(sticky: true, breakable: false, width: 100%, {
    set par(justify: false)
    text(size: 10.5pt, weight: 700, fill: ink, company)
    sep
    text(size: 9.6pt, weight: 600, fill: accent2, title)
    sep
    text(size: 9.3pt, weight: 600, fill: accent, dates)
    sep
    text(size: 9.3pt, fill: muted, location)
  })
  v(6pt)
}

// --- Projects, kinds and notes: drawn only in this MASTER view ---------------
// A standalone, undated, bold project name sitting where a job title goes is
// read as an EMPLOYER by resume parsers. Measured on this file 2026-11-22: six
// project headers + three role/location rows + three bullet-wrap lines made one
// parser report 16 employers for a 3-employer career, every one flagged "start
// date missing". Workday then asks for a company on each phantom row and will
// not let you submit until they are filled in by hand.
// So pilot NEVER writes a #project line into a resume it sends: the name leads
// the project's first bullet inline, inside the *...* emphasis the tailor
// protects character for character (pilot/resume.py render()). #project only
// draws a heading when THIS file is compiled directly, for reading.
// Do NOT give projects date ranges - that makes them look MORE like employers.
#let project(name, desc) = block(sticky: true, above: 11pt, below: 7pt,
  text(size: 9.6pt, weight: 700, fill: accent2, name)
    + text(size: 9pt, fill: muted)[ (#desc)])

// #kind(...) ends a bullet and names what it is evidence of: "ai", "platform",
// "backend"; "summary" marks a bullet that sums up its job's other bullets.
// pilot cuts it from the bullet before anything reads the text and
// uses it to set each role's mix (pilot/fit.py mix()). It draws nothing.
#let kind(..kinds) = none

// #note(title, items...) is master-only reading: how a bullet works, what an
// interviewer will ask, which number is still missing. pilot strips every
// #note before it parses this file, so none of it can reach a sent resume, the
// anti-fabrication corpus, the scoring profile or an application answer.
#let note(title, ..items) = block(
  width: 100%, breakable: true, above: 6pt, below: 9pt,
  inset: (x: 8pt, y: 6pt), radius: 3pt, fill: chipbg, {
    set text(size: 8.2pt, fill: muted)
    set par(leading: 0.55em, spacing: 0.6em)
    text(weight: 700, fill: accent, title)
    for item in items.pos() {
      parbreak()
      if item.contains("\n") { raw(item, block: true) } else { item }
    }
  })

// --- Masthead --------------------------------------------------------------
#block(spacing: 0pt, grid(
  columns: (1fr, auto),
  column-gutter: 18pt,
  align: (left + bottom, right + bottom),
  {
    text(size: 23pt, weight: 700, fill: ink, tracking: -0.2pt)[Firstname Lastname]
    v(3.5pt, weak: true)
    // Must stay on ONE line: a wrapped subtitle extracts as "... SENIOR SOFTWARE"
    // + a bare "ENGINEER" line, splitting the title keyword in two. Shrink the
    // size or the tracking before adding words here.
    text(size: 8.4pt, weight: 600, fill: accent2, tracking: 0.3pt)[SENIOR SOFTWARE ENGINEER]
  },
  {
    set text(size: 8.7pt, fill: muted)
    set par(justify: false)
    let dot = text(fill: accent2, weight: 700)[ · ]
    stack(
      spacing: 4.5pt,
      [you\@example.com] + dot + [+91-90000-00000],
      [Bengaluru, India] + dot
        + link("https://linkedin.com/in/you")[linkedin.com/in/you],
    )
  },
))
#v(9pt, weak: true)
#box(width: 100%, height: 2.2pt, radius: 1.1pt,
     fill: gradient.linear(accent, accent2, hair))
#v(2pt)

#section("Professional Summary")
Senior Software Engineer with *6 years* building payment and ledger backends on Java and Kafka. Replace this with three sentences about your own work: pilot rewrites it for each job, from your bullets only.

#section("Technical Skills")
*Languages and Frameworks:* Java, Spring Boot, Python \
*Databases and Storage:* PostgreSQL, Redis, Elasticsearch \
*Cloud and Infrastructure:* AWS, Kubernetes, Kafka, Prometheus

#section("Work Experience")

// "Sep", not "Sept": contract.py's EMPLOYER_RE matches a 3-letter month.
#job("Acme Payments", "Senior Software Engineer", "Aug 2022 - Present", "Bengaluru")

- Mentored four engineers through design and code reviews #kind("backend")

#project("Settlement Service", "the service that settles merchant payments")
- Owned the settlement service processing *20,000 transactions per second* across two regions #kind("backend")
- Cut p99 latency of the ledger API by *35%* by replacing per-row queries with batched reads #kind("backend")

#project("Payouts Platform", "internal platform that schedules merchant payouts")
- Designed the scheduler that moved *1.2 million payouts a day* off cron jobs #kind("platform", "backend")
- Added idempotency keys and a retry queue, ending duplicate payouts #kind("backend")

#note("Notes like this one are yours alone",
  "pilot strips every #note before parsing, so nothing here reaches a sent resume.")

#job("Widget Labs", "Software Engineer", "Jul 2019 - Jul 2022", "Pune")

- Split a monolith into four services, cutting deploy time from *40 to 8 minutes* #kind("platform")
- Built the search indexing pipeline on Kafka and Elasticsearch #kind("backend")

#section("Education")

#text(size: 10.2pt, weight: 700, fill: ink)[Bachelor of Engineering (B.E.), Computer Science]#sep#text(size: 9.4pt, fill: accent2)[Your College]#sep#text(size: 9.3pt, fill: muted)[2019]

#section("Projects")

- *Side Project* (#link("https://example.com")[example.com]): one line on something you built outside work.
