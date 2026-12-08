# Epoch API notebooks

Read the saved outputs by opening a notebook. To run an example with your own
account, install the Epoch Python SDK, open the notebook in Jupyter, and set
`EPOCH_API_KEY` in the kernel environment. Run **Connect**, **Ask**, **Wait**,
and **Read** in order. The **Ask** cell sends a request.

| Notebook | What it shows |
| --- | --- |
| [AP01 · Compare monthly returns](AP01-compare-monthly-returns.ipynb) | A question about SPY and QQQ, progress as Epoch works, and a saved written answer. |
| [AP02 · Compare volatility](AP02-compare-volatility.ipynb) | A summary and a structured volatility table for MSFT and SPY. |
| [AP03 · Mixed outputs through the API](AP03-mixed-outputs.ipynb) | A live API run with a written brief, JSON summary, performance table, trade counts, and verified conversation cleanup. |
| [AP04 · Rank liquid S&P 500 stocks](AP04-sp500-liquidity-screen.ipynb) | A ranked liquidity screen with a paged shortlist and coverage counts. The DEV run is pending. |
| [AP05 · Compare markets around CPI releases](AP05-cpi-cross-market.ipynb) | A release-by-release comparison across futures, FX, yields, and Bitcoin. The DEV run is pending. |
| [AP06 · Research data saved in Space](AP06-sales-in-space.ipynb) | A question that finds a saved sales dataset and checks the answer against synthetic sample data. The DEV run is pending. |

Run **Wait** while the request is active to watch the API progress stream.
AP03's saved output shows the timeline from the completed run's records.
The final cell records verification for the saved example.

Keep the request files next to their notebooks when exporting the folder. The
notebooks show the study settings and load the exact output schemas from those
files.
