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

Run **Wait** while the request is active to watch the API progress stream.
AP03's saved output shows the timeline from the completed run's records.
The final cell records verification for the saved example.

Keep [AP03's request file](AP03-request.json) next to its notebook when exporting
the folder. The notebook shows the study settings and loads the exact output
schemas from that file.
