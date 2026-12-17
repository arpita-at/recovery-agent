# recovery-agent

**Revenue recovery for e-commerce sellers, on both sides of the business.** On 1P it
reads an invoice, a channel GRN and a carrier POD and decides whether a consignment was
short-received or damaged in transit, who owes the money, and whether the claim window is
still open. On 3P it reads a marketplace settlement report against the contracted rate
card and finds the commission, shipping and weight the marketplace overcharged, the RTO
units that never came back, and the orders lost in transit.

Rules decide. A model is used only to draft the claim narrative, and only from evidence
it was handed. **Nothing here files a claim, sends an email, or posts a credit note.** A
person approves every rupee.

Sample data is synthetic. There are no real orders, vendors or settlement reports in this
repo.

```
invoice + channel GRN + carrier POD        marketplace settlement + rate card
              │                                          │
              ▼                                          ▼
      classify the gap (rules)                   find every leak (rules)
      6 causes, checked in order                 7 types, all tested per order
              │                                          │
              └──────────────┬───────────────────────────┘
                             ▼
                 name the defendant (rules)   channel, carrier, or marketplace
                 check the window  (rules)    days left before the claim dies
                 check the evidence(rules)    what is missing to file
                             │
                             ▼
                 draft the narrative (claude) only from the evidence given
                             │
                             ▼
                 a person files it   (human)  nothing leaves this report by itself
```

---

## The finding this exists to surface

**Most of the money is not lost to fraud or to hard disputes. It is lost to arithmetic
nobody checks, and to claim windows nobody tracks.**

Two numbers from the synthetic sample make the point.

**On 1P, the biggest single claim in the sample is already dead.** `SO-88419` is
₹4,176 short-received from Myntra, the finding is correct, the evidence is complete, and
the GRN went final on 30 October. The Myntra window is 45 days. By 17 December the claim
is three days past expiry and the money is simply gone. A queue sorted by value would
still have it near the top of page one, unclaimed, forever.

**On 3P, the leaks are small and there are a lot of them.** Eleven separate overcharges
across ten orders, averaging ₹34 each. Individually none is worth a phone call. The point
is that they are systematic: the same catalogue dimension that overcharges one order
overcharges every order of that SKU, for as long as nobody re-measures the box.

| Cause | Claims | Value | Owed by |
|---|---:|---:|---|
| `short_received` | 2 | 11,040.00 | channel |
| `transit_damage` | 1 | 4,470.00 | carrier |
| `lost_in_transit` | 1 | 459.00 | marketplace |
| `rto_not_returned` | 1 | 315.00 | marketplace |
| `commission_overcharge` | 5 | 135.46 | marketplace |
| `weight_overcharge` | 3 | 130.16 | marketplace |
| `shipping_overcharge` | 2 | 104.00 | marketplace |
| `settlement_short` | 1 | 15.00 | marketplace |

---

## The metric this tool reports that most claims tools do not

**Declined share: of every gap found, what proportion did the rules refuse to claim?**
On the sample it is **27.3%**.

A claims process that raises a claim on every arithmetic difference it sees will have its
claims refused in bulk, and the channel stops reading them. The declined share is the
instrument for that: if it trends toward zero, the rules have stopped discriminating and
the claims going out are about to start damaging the relationship they depend on.

So the report separates three numbers that are usually merged into one:

- **recoverable** — a named defendant owes it, evidence complete, window open
- **blocked** — a named defendant owes it, but a document is missing or the window closed
- **not a claim** — a gap exists and nobody owes anything, with the reason written out

The third list is the deliverable most teams never build, and it is the one that keeps a
claims process credible.

---

## 1P: the six causes, and why the order matters

A quantity gap between an invoice and a channel GRN has six possible meanings. Only two
of them are money. Each cause is checked only after every cause above it is ruled out,
because several can look true at once.

| # | Cause | Owed by | What it means |
|---|---|---|---|
| 1 | `uom_mismatch` | nobody | We invoice eaches, the channel receives cases. Not a short. |
| 2 | `grn_not_recorded` | nobody | Blank GRN. Nothing posted yet, so nothing is owed. |
| 3 | `grn_open` | nobody | Receipt in progress; quantities still move. Too early. |
| 4 | `cancelled` | nobody | Channel withdrew the demand. Goods were never owed. |
| 5 | `over_received` | nobody | GRN exceeds the invoice. A book gap, never money. |
| 6 | `transit_damage` | **carrier** | POD shows boxes missing or damage noted at the gate. |
| 7 | `short_received` | **channel** | Clean POD, GRN final, fewer units recorded. |

### The four traps, each one a test

**A case pack is not a 96% short.** `SO-88412` invoices 960 eaches of almonds and the
GRN comes back as `40`. The naive comparison reads a 920-unit short worth ₹108,928 and
raises the largest claim in the file. It is 40 cases of 24, which is 960 units, which is
the entire consignment, received in full. This is checked first for exactly that reason.

**A blank GRN is not a zero receipt.** Read blank as zero and every line the channel has
not yet posted becomes a 100% short claim. Blank means the channel has told us nothing,
and a claim needs something.

**An open GRN spends the window for nothing.** Quantities move until the channel closes
the receipt. A claim filed against an open GRN is both wrong and wasted.

**The same quantity gap has two different defendants.** `SO-88412` and `SO-88413` are both
short. One has a clean POD, so the channel received less than we sent and the channel
owes. The other has two cartons undelivered and a broken seal, so the goods never arrived
and the carrier owes. Identical arithmetic, different defendant, different evidence pack,
different portal. The POD is the only thing that tells them apart.

---

## 3P: seven leak types, all tested on every order

| Leak | What it compares |
|---|---|
| `commission_overcharge` | Commission deducted against the contracted category rate |
| `shipping_overcharge` | Shipping deducted against the rate card for that weight and zone |
| `weight_overcharge` | Weight billed against `max(actual, volumetric)` |
| `lost_in_transit` | Orders never delivered and never returned |
| `rto_not_returned` | RTO initiated, unit never received back, forward and reverse freight already paid |
| `return_not_restocked` | Returned, received, never restocked. **Ours, not theirs.** Valued at zero and never claimed. |
| `settlement_short` | Bank credit below expectation with no deduction line explaining it |

### The bug this file documents against itself

The first version returned **one verdict per order**, checked in order of how provable
each cause was. That is wrong, and the sample proves it. Order `405-7782011` carries a
₹15.96 commission overcharge and a ₹56.00 shipping overcharge. Commission was checked
first, so the report named the commission and lost the shipping: a third of what was owed.

Each cause is independent, so every cause is now tested on every order. The fix surfaced
four more leaks the single-verdict version had masked. `test_a_larger_leak_is_not_masked_by_a_smaller_one`
exists so it cannot come back.

The one place the independence has to break is `settlement_short`. It is the residual
"the bank paid less and no line explains it" claim, so it subtracts whatever the named
causes already account for. Otherwise the same rupees are claimed twice, once with a
reason and once without, which is how a seller gets a whole batch rejected.

### Volumetric weight, the leak nobody checks

Chargeable weight is `max(actual, L×B×H ÷ divisor)`, and the divisor differs by
marketplace. The overcharge is almost never in the actual weight. It is in a dimension
typed once, wrongly, into a catalogue three years ago, quietly overcharging every
shipment of that SKU since. Finding it needs the catalogue dimensions and the rate card
in the same place at the same time, which is why it is usually never found at all.

---

## Prioritisation: rupees per remaining day, not rupees

Claims are ranked by `value ÷ days_left`, filable first, expired last.

A ₹4,000 claim expiring tomorrow outranks a ₹90,000 claim with three weeks to run,
because the second one can wait and the first one cannot. Almost every claims queue in
production is sorted by value, and the predictable result is that small urgent claims die
of old age while large patient ones get worked first.

Windows are per channel, from the date the GRN goes final: Zepto, Blinkit and Instamart
15 days, Amazon and Flipkart 30, Myntra 45.

## Evidence completeness

A correct finding with an incomplete evidence pack is a claim that gets refused once and
rarely reopened. Each defendant takes different proof, and a carrier claim is worth
nothing without the exception written on the POD itself. Without a noted exception the
carrier says the consignment was delivered clean, and on their paperwork it was.

The report lists exactly which documents are missing per claim, so the blocked pile is a
work queue and not a mystery.

---

## Run it

```bash
pip install -r requirements-dev.txt
pytest                                  # 39 tests
uvicorn app.main:app --reload           # then open http://127.0.0.1:8000
```

The demo view at `/` scores the synthetic sample. `POST /api/report` takes any
combination of the three CSVs: 1P only, 3P only, or both.

```bash
curl -s -F consignment_lines=@samples/consignment_lines.csv \
        -F pods=@samples/pods.csv \
        -F settlement_orders=@samples/settlement_orders.csv \
        http://127.0.0.1:8000/api/report | jq .totals
```

Set `RECOVERY_API_TOKEN` before exposing it anywhere.

## Layout

| Path | What it holds |
|---|---|
| `app/shortfall.py` | 1P data model and CSV loading. Blank-versus-zero lives here. |
| `app/classify.py` | The six 1P causes, in order. Pure functions, no I/O. |
| `app/settlement.py` | The seven 3P leak types and volumetric weight. |
| `app/recovery.py` | Claim windows, evidence packs, urgency ranking. |
| `app/pipeline.py` | Runs both sides and builds the report. |
| `app/main.py` | FastAPI. Files nothing with anybody. |
| `tests/` | 39 tests. Every trap above is one of them. |

## Scope, and what is deliberately left out

**In scope:** finding the leak, pricing it, naming the defendant, checking the window,
listing the evidence, and ranking the queue.

**Out of scope, on purpose:** filing anything. No portal integration, no claim submission,
no email, no credit note, no ledger posting. The moment a tool like this can file by
itself, somebody has to own the false claims it files at three in the morning, and the
honest answer is that the rules are not good enough to carry that and neither is the
model.

Also out: disputing a debit note the channel has already raised against us. That is the
mirror image of this problem and wants its own rules.

Apache-2.0.
