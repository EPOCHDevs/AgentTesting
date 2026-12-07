# Epoch API notebooks

Read the saved outputs by opening a notebook. To run an example with your own
account, install the Epoch Python SDK, open the notebook in Jupyter, and set
`EPOCH_API_KEY` in the kernel environment. Run **Connect**, **Ask**, **Wait**,
and **Read** in order. The **Ask** cell sends a request.

| Notebook | What it shows |
| --- | --- |
| [AP01 · Compare monthly returns](AP01-compare-monthly-returns.ipynb) | A question about SPY and QQQ, progress as Epoch works, and a saved written answer. |
| [AP02 · Compare volatility](AP02-compare-volatility.ipynb) | A summary and a structured volatility table for MSFT and SPY. |
| [AP03 · Test mixed outputs](AP03-mixed-outputs.ipynb) | DEV review. The AAPL backtest completed on two attempts, and saved API output delivery is still open. |

The final cell records verification for the saved example. The inline progress
display shown in these examples was verified with the notebook progress update
to the SDK.

Keep [AP03's request file](AP03-request.json) next to its notebook when exporting
the folder. The notebook shows the study settings and loads the exact output
schemas from that file.
