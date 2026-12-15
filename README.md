# Fleet status simulation & management tool

**[Open the live dashboard](https://fleet-status-simulation.streamlit.app/)** (if it's asleep, click the button to wake it up and give it a minute)

Which train needs attention first today, and why? The answer is usually spread over a fault log, an exam schedule, a cleaning contractor's job sheets and a pile of free-text messages from staff, each with its own IDs, codes and gaps.

This project brings those sources together into one status per train set and a daily priority list. An LLM reads the free-text reports, dbt combines everything in DuckDB, and a Streamlit dashboard shows the result. All data is synthetic, so the results can be checked at every step.

I've got the idea for this from a project I worked on for my graduation thesis. During the project, I had to work with a lot of different sources of data scattered over multiple places, so it was very hard to have a comprehensive view of the train state, and to reconcile the state against what happened on service for downstream analysis of passenger satisfaction. So I built this tool as something I wished I had back then, and something I think would be very useful for the train managers & crew I worked with :)

![Fleet overview with the priority list](docs/overview.png)

## The problem

What state is set 119 in, and does anything need fixing before it runs tomorrow? On 30 November, the answer is spread over five places:

**Fault log**

| fault_ref | unit | car | fault_code | description | raised | priority | status | closed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| F001355 | 119 | 4 | IN10 | SEAT WONT RECLINE CAR 4 | 18/11/2026 10:09 | P3 | CLOSED | 19/11/2026 03:39 |
| F001387 | 119 | 4 | IN10 | SEAT BROKEN - CAR 4 | 21/11/2026 13:04 | P2 | IN WORK |  |
| F001391 | 119 | 2 | WC12 | SINK NO WATER - CAR 2 | 21/11/2026 21:59 | P2 | OPEN |  |

**Exam schedule**

| task_no | unit | exam | due | planned | status | completed |
| --- | --- | --- | --- | --- | --- | --- |
| WO00190 | TS-119 | A-EXAM | 14-Aug-2026 | 17-Aug-2026 | OPEN |  |
| WO00439 | TS-119 | A-EXAM | 22-Nov-2026 | 19-Nov-2026 | COMPLETE | 20-Nov-2026 |

**Cleaning log**

| job | date | unit | clean | start | finish | score |
| --- | --- | --- | --- | --- | --- | --- |
| CJ01301 | 29/11/2026 | Unit 119 | ROUTINE | 18:57 | 20:57 | 9/10 |

**Train allocation**

| date | train | dep | origin | destination | unit_1 | unit_2 | status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-01 | T101 | 09:00 | Harbourside | Northgate | 119 | 120 | PLANNED |

**Staff messages**

| report_id | submitted_at | reporter_role | text |
| --- | --- | --- | --- |
| R01731 | 2026-11-20 02:17:00 | depot_staff | unit 119 E1 exam done 02:03, all ok. |

These rows come straight from the [source files](data/sources) with three columns in the exam table left out.

If read separately, it's easy to get these wrong:

- **One exam looks three months overdue**, but nothing is. That exam was skipped, and nine newer exams of the same type have been completed since.
- **The seat looks like a new fault**, but it already broke on 18 November, was fixed on 19 November and broke again two days later.
- **The names and dates don't match.** `119`, `TS-119` and `Unit 119` are the same train, `A-EXAM` and `E1` are the same exam, and dates come in three formats.

Combined, they say this:

> **S119, rank 2 of 22:** 2 open medium faults (1 repeating), no overdue exams, last clean 9/10, next service 1 December 09:00.

Furthermore, some details are only in a message. This one, about set 110, describes a safety fault that was not recorded in the system:

> "110 job done, 09:26 today - passenger emergency alarm in coach 8 wasn't operating, repaired and tested ok."

## Results

The data is synthetic and the fleet is simulated, so it's known exactly what happened to every train: each fault, repair, exam and clean. The tool doesn't see that. It only gets the messy logs and messages, like the ones above, and has to work out the state of each set from them. Its answers are then compared with what really happened.

### Does it understand the staff messages?

An LLM, called the assistant here, reads each message and turns it into a record:

| What it has to do                                                         | How often it's right      |
| ------------------------------------------------------------------------- | ------------------------- |
| Tell what the message is about: a fault, maintenance, cleaning or a delay | 1,745 of 1,840 messages   |
| Pick the right fault type from a list of 37                               | 403 of 405 fault messages |
| Ask which set it is when the message doesn't say                          | 85 of 88 messages         |

The first row has 95 mistakes, and 91 of them are the same one. For example:

> "115 coach 1 outside door wouldn't open, repaired and done 06:55 today."

This should give one record, a repair, because the door fault was already in the fault log. The assistant recorded the repair, but also recorded the fault again.
However, these 91 mistakes have virtually no effect, since every fault from a message is first compared with the fault log, and it's ignored if it's already there. The other 4 are different mistakes.

### Why use an LLM for this?

Because staff describe the same problem in many different ways. To test this, the 405 fault messages were also read without an LLM, by searching for fixed words:

| What to find in the message | Searching for words | LLM        |
| --------------------------- | ------------------- | ---------- |
| Set number                  | 405 of 405          | 403 of 405 |
| Fault type                  | 240 of 405          | 403 of 405 |

A set number is always three digits, so it's easy to find without an LLM, unlike a fault type. For example, the word search looks for "not cooling", so it misses this message, but the LLM understands it:

> "Set 112 coach C8, saloon AC blowing warm, no cooling. Noticed 1416 today."

You could add "no cooling" to the word list, and the search would score better, but this is unrealistic as the list would never be finished as more problems appear.

### Is the final status right?

This is the state of all 22 sets on 30 November, after combining the logs and the messages.

| Checked for each set | Right for |
|---|---|
| Overdue exams | 22 of 22 sets |
| Number of open faults | 20 of 22 sets |
| Latest cleaning score | 19 of 22 sets |

About 5% of the records were left out of the logs on purpose, as happens in real systems. The messages fill some of those gaps: the dashboard picks up 23 faults that aren't from the fault log, but from a message. 20 of them are right, because the fault log really missed them. The other 3 are mistakes:

- **Two faults are counted twice:** For example, the fault log says "CAB EQUIP FAULT" and a message says "The windscreen wiper is failing to operate". That is one fault, but the tool didn't recognise it and counted two.
- **One isn't a fault:** After a clean, a message said "a couple of table surfaces were missed". That means they weren't cleaned, but the tool read it as a damaged table.

**These scores are probably better than they would be in real life.** The messages were written by another LLM, so they are more uniform and tidier than what real staff would write.

All scores, with examples of mistakes, are in [evaluation/results.md](evaluation/results.md).

## How it works

```mermaid
flowchart LR
    truth[("Truth<br/>simulated fleet")] --> exports["Exports<br/>fault log, exams, cleaning,<br/>delays, train allocation"]
    truth --> reports["Free-text reports<br/>from staff"]
    reports --> assistant["Intake assistant<br/>(LLM)"]
    exports --> dbt["dbt + DuckDB<br/>clean, match, combine"]
    assistant --> dbt
    dbt --> mart["Data mart: fleet_status<br/>status and priority per set"]
    mart --> dashboard["Dashboard"]
    truth -.-> evaluation["Evaluation"]
    assistant -.-> evaluation
    mart -.-> evaluation
```

1. **Simulate a fleet from a rail system.** 22 train sets over six months, with faults, repairs, exams, cleans and delays (though delays are not used yet in this version). This is what really happened.
2. **Make it messy.** Each source system exports its own version, with different ID and date formats, old fault codes, vague notes and, in most of them, about 5% of records missing. An LLM writes 1,840 staff reports with shorthand, typos and missing details.
3. **Read the reports.** The intake assistant turns each report note into structured records (fault, maintenance, cleaning or delay), or asks a question when something essential is missing. Its answers must fit a fixed schema, and fault types must come from the reference list.
4. **Combine.** dbt converts all IDs, codes and dates to one format, then brings the logs and the messages together. If something is in both, it should count only once.
5. **Build the data mart.** From the combined data, dbt builds `fleet_status`: one table with one row per trainset, showing its open faults, overdue and next exams, latest clean and next service. The dashboard's overview is built on this table.
6. **Rank.** In the same table, each set gets a score from 0 to 100, based on open faults, overdue exams and cleanliness, with the reason in words. The points are in [dbt_project.yml](dbt/dbt_project.yml).

### Design choices

- **The LLM only reads the messages:** Everything after that, such as comparing them with the logs, giving points and ranking the sets, is done with fixed rules in SQL. The same data always gives the same ranking, and you can look up why a set is ranked where it is.
- **Nothing is guessed to minimize hallucination:** A note like "DOOR FAULT" that fits several fault types is left without a type and flagged.
- **One table per subject:** Log records and report records sit together, with a column saying where each row came from.

## The dashboard

**Set detail** shows the condition of one set in detail: why it is ranked where it is, when it runs next, and its faults, exams and cleaning history.

![Details for one set](docs/set_detail.png)

**Try the assistant** turns your own report into records, checks if each one is already known, and lets you save them.

![One report turned into several records](docs/assistant.png)

## Run it

You need [uv](https://docs.astral.sh/uv/), which installs the right versions of Python and the packages. The synthetic data is included, so you don't need an API key to generate it.

```
uv sync
cd dbt
uv run dbt build
cd ..
uv run streamlit run src/fleet_status_management/dashboard/app.py
```

At the end, `dbt build` shows three warnings about records that have something missing, such as the set number or the fault type. This is expected.

To check the scores under [Results](#results) yourself, run the evaluation. It compares the tool's output with what really happened in the simulation:

```
uv run python -m fleet_status_management.evaluation.evaluate
```

The scores are written to [evaluation/results.md](evaluation/results.md).

**Try the assistant** calls an LLM through [OpenRouter](https://openrouter.ai), so that page needs a key. Put it in a file called `.env` in the project folder (remember to not commit any key):

```
OPENROUTER_API_KEY=your-key
```

<details>
<summary>Generate the data again from scratch</summary>

The second and third steps make several thousand paid LLM calls. The reports will be worded differently, so the scores will change a little.

```
uv run python -m fleet_status_management.truth.generate
uv run python -m fleet_status_management.sources.generate
uv run python -m fleet_status_management.intake.extract
```

Then run `dbt build` and the evaluation as above. The settings are in `config.yaml` (fleet), `sources.yaml` (how messy the sources are) and `pipeline.yaml` (the assistant).

</details>

## Limitations

- **Some faults stay "unknown".** For 14 faults, a message says something is broken, but the tool finds no record of a repair. Most of them are missing from the fault log, which is where repairs are recorded, so their status is also unknown. A separate repair log as an extra source would solve this.
- **Recurring faults are not always recognised.** A simple rule marks a fault as "came back" if the same type of fault was raised in the same coach in the 21 days before. In the data, 215 faults really came back. The rule recognised 144 of them, and treated the other 71 as new faults. It also made the opposite mistake: 47 new faults were marked as "came back".
- **It's a snapshot.** The status is for one day. Reports saved on the assistant page go to separate tables, so they don't change the status or the ranking.

## Not used yet: delays and complaints

Delays and passenger complaints are already generated, both in the simulation and as source files, and the assistant can already read messages about delays. They aren't used in the status or the dashboard yet, because they belong to a train journey, not to a set.

The plan is to:
1. Link each delay and complaint to the sets that ran that journey, using the train unit allocation.
2. Link it to the fault that caused it, if there was one.
3. Show which faults cause the most delays and complaints, so they can count in the priority list.

## Where things are

| Folder | What's in it |
|---|---|
| `src/fleet_status_management/truth` | the fleet simulation |
| `src/fleet_status_management/sources` | the messy exports and reports |
| `src/fleet_status_management/intake` | the intake assistant: prompt, schema, validation |
| `dbt` | the warehouse models and tests |
| `src/fleet_status_management/evaluation` | scoring against the truth |
| `src/fleet_status_management/dashboard` | the Streamlit app |
| `data` | the synthetic dataset |
| `seeds` | fault types and exam types |
