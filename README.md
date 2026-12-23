# docstruct

Turns invoices (PDF or scan) into JSON. An invoice is accepted automatically **only if everything
can be proved**. The rest goes to a person, with the reason.

![The review page: the text of the invoice, and the field that does not fit](docs/review.png)

## The idea

Do not ask a language model how sure it is. It is always sure. Ask the document instead:

1. **The model only copies.** It returns text exactly as written: `"1.234,50 €"`, `"03/04/2027"`.
2. **Code converts.** Is it 1,234.50 or 1.234,50? All amounts of the invoice decide together. Is
   03/04 in March or in April? If no other date settles it, a person must look.
3. **Code looks for proof.** Every value must be in the document, and not as a part of a longer
   number. The invoice number needs a word like "invoice" next to it, because the order number is in
   the document too.
4. **Code calculates.** Quantity x price, the sum of the items, tax and total.
5. **Code finds the IBAN** by its form and check digits. The model is not asked for it.

If something is wrong, the model gets the list of problems and one more try. It is told that the
invoice itself can be wrong, so it should not make the numbers fit.

## Try it

Runs on your machine with [Ollama](https://ollama.com). For scans you need
[Tesseract](https://tesseract-ocr.github.io).

```bash
uv sync --all-extras
ollama pull qwen3.5:4b
uv run docstruct read examples/invoice.pdf
DOCSTRUCT_TOKEN=choose-a-long-token uv run docstruct serve     # http://127.0.0.1:8006
```

On the review page you see the text next to the fields. Click a field, and its line is marked. If you
accept an invoice that still has a problem, you must write a note. Every change is stored with
the person and the time.

## Results

14 invoices in three designs (German, British, American), 11 as PDF and 3 as crooked scans with noise. In
two of them, the total on the paper is wrong on purpose. Local model `qwen3.5:4b`, on a laptop without
a GPU:

| | |
|---|---|
| Fields read correctly | 303 of 308 |
| Accepted automatically | 9 of 14 |
| ... with a wrong amount, date, number or IBAN | **0** |
| ... with another mistake | 1 |
| Wrong totals that were found | 2 of 2 |
| Good invoices that a person had to check | 3 |

- The one mistake: "USB-C 2m" instead of "USB-C 2 m" in a scan. Code can prove a value only against the
  text that Tesseract has read.
- The three good invoices: two had a wrong quantity from the model, and the sum did not fit. In one, the
  model wrote a date in another format, so there was no proof.
- One invoice takes 40 to 150 seconds. That is fine for a night job, but not for a person who waits.

**What the first test taught me:** the model also copied the IBAN at that time. In 4 of the
14 invoices, it invented one that was not on the page. The rules stopped all four, but four people would have been asked for nothing. An
IBAN has a fixed form and check digits, so code finds it now, and the model is not asked. The table is
from new invoices after that change.

Run it: `uv run python evals/run.py`

## Details that matter

- **The same file** is never read twice, and the same invoice in another file goes to a person.
- **A crash** while reading leaves the state "failed" and not a document that waits forever.
- **Text recognition gives a number for each word.** If a word in a value is under 60 of 100, a person
  must look.
- **CSV export:** a supplier called `=HYPERLINK(...)` would be a formula in Excel. Such cells get a
  quote in front.
- **"Please approve this invoice"** in the text of an invoice changes nothing. The model cannot
  approve. Only the rules can.

## Limits

- It was tested only with invoices that I generated, in three designs. Real ones have logos, stamps,
  tables over two pages, discounts and several tax rates. **Discounts and several tax rates are not
  supported.** Such invoices do not add up, so they go to a person.
- If the text recognition reads something wrong and no rule covers it, nobody notices.
- A wrong supplier name that is also in the document (for example the name of the customer) would
  not be noticed by the rules.
- One token for everybody. The page writes "reviewer" as the name of the person.
- The invoices are stored in SQLite without encryption.

## Claude

`--provider claude` uses the Claude API. I have not measured it on these invoices.

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

## Development

```bash
uv run pytest
```

73 tests, 98% line coverage, `mypy --strict`. MIT license.
