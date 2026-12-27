# Power station units

A live web page showing which generating units are running at nine NSW and Queensland power stations, and when the others are due back: Bayswater, Eraring, Vales Point, Mt Piper, Callide, Kogan Creek, Millmerran, Swanbank E and Wivenhoe.

**Page:** https://hby8cyb748-del.github.io/power-station-monitor/

## How it stays current

A timer in this repository (`.github/workflows/refresh.yml`) runs about every ten minutes. It reads AEMO's public files, works out each unit's status, and saves the result on the `data` branch. The page checks for new figures every minute while it is open. Nothing else is involved, and there is nothing to pay for or sign in to.

| What | AEMO file |
|---|---|
| Output now | `Dispatch_SCADA`, every 5 minutes |
| Availability to the end of tomorrow | `PDPASA_DUIDAvailability`, every half hour |
| Availability for the coming week | `STPASA_DUIDAvailability`, every hour |
| Outages out to three years | `MTPASA_DUIDAvailability`, Monday to Saturday |

Every start, stop and moved return date is added to `history.csv`.

## Put it live (once)

1. Settings, General, Danger Zone: change the repository's visibility to public. Free accounts need this for a website, and it starts the timer.
2. Settings, Pages, Build and deployment: deploy from a branch, choose `main` and `/ (root)`, and save.

## If it stops updating

Open the Actions tab, choose Refresh, and press Run workflow. GitHub pauses timers in public repositories after 60 days without activity. Each change saved to `history.csv` is a commit, so that shouldn't happen in normal use.

## Change it

- **Units:** edit the list near the top of `scripts/refresh.py`, using AEMO's unit IDs.
- **Page:** everything is in `index.html`.
- **Tests:** `python3 -m unittest discover tests`

## Credits

Data from [AEMO](https://www.nemweb.com.au/REPORTS/CURRENT/). Return dates are the operators' own estimates. This page isn't connected with AEMO or the station operators. The typeface is [B612](https://github.com/polarsys/b612), under the SIL Open Font License (`fonts/OFL.txt`).
