# Epoch API notebooks

Read the saved outputs by opening a notebook. To run an example with your own
account, install the Epoch Python SDK and open the notebook in Jupyter. Set
`EPOCH_API_KEY` and set `EPOCH_API_URL` for the environment you are testing.
Run **Connect**, **Ask**, **Wait**, and **Read** in order. The **Ask** cell
sends a request.

| Notebook | What it shows |
| --- | --- |
| [AP01 · Compare monthly returns](AP01-compare-monthly-returns.ipynb) | A question about SPY and QQQ, progress as Epoch works, and a saved written answer. |
| [AP02 · Compare volatility](AP02-compare-volatility.ipynb) | A summary and a structured volatility table for MSFT and SPY. |
| [AP03 · Mixed outputs through the API](AP03-mixed-outputs.ipynb) | Passed on DEV RC142. The JSON and table reopened after thread cleanup. The reported 25 closed trades matched the Native ledger. |
| [AP04 · Rank liquid S&P 500 stocks](AP04-sp500-liquidity-screen.ipynb) | DEV returned 20 ranked listings on four pages. The coverage counts reconcile to 503 screened listings. |
| [AP05 · Compare markets around CPI releases](AP05-cpi-cross-market.ipynb) | DEV returned 12 CPI releases with futures, FX, and Bitcoin. Intraday Treasury yield observations were unavailable. |
| [AP06 · Research data saved in Space](AP06-sales-in-space.ipynb) | The default import could be read but did not qualify for a study. The reviewed import returned all four correct totals by month and region. |
| [AP07 · Continue in a fresh notebook](AP07-continue-research.ipynb) | Reproduced on DEV RC142. The first answer reopened. Checkpoint validation left the fresh-kernel follow-up queued. |
| [AP08 · Run a saved study for new dates](AP08-run-saved-study.ipynb) | Reproduced on DEV RC142. The CPI calculation finished and the original answer reopened. The new saved-answer reference was empty. |
| [AP09 · Correct an incomplete request](AP09-correct-request.ipynb) | The first request gave structured guidance. The corrected request published its answer. |
| [AP10 · Read actionable API failures](AP10-actionable-api-errors.ipynb) | Live data, access, and response error examples, with the remaining controls identified. |
| [AP11 · Reconnect without duplicates](AP11-reconnect-without-duplicates.ipynb) | A dropped progress stream reopened and the same key resolved to the original operation. |
| [AP12 · Keep API requests one-shot](AP12-api-clarification.ipynb) | The API rejected an unsupported interaction setting and returned guidance for an incomplete request. |
| [AP13 · Reopen with the right account](AP13-reopen-and-access.ipynb) | Owner reads and credential refusals were verified. A second authorized account is still needed for the isolation check. |

Run **Wait** while the request is active to watch the API progress stream.
The saved notebook retains the completed steps. The final cell records the
checks and thread cleanup for the example.

Keep the request files next to their notebooks when exporting the folder. The
notebooks show the study settings and load the exact output schemas from those
files.
