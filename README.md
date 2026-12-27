# Power station units

A live web page showing which generating units are running at nine NSW and Queensland power stations, and when the others are due back: Bayswater, Eraring, Vales Point, Mt Piper, Callide, Kogan Creek, Millmerran, Swanbank E and Wivenhoe.

**Page:** https://hby8cyb748-del.github.io/power-station-monitor/

## How it stays current

GitHub runs `.github/workflows/refresh.yml`, which reads AEMO's public files, works out each unit's status, and saves the result on the `data` branch. It then waits ten minutes and starts itself again. The page checks for new figures every minute while it is open. Nothing else is involved, and there is nothing to pay for or sign in to.

| What | AEMO file |
|---|---|
| Output now | `Dispatch_SCADA`, every 5 minutes |
| Availability to the end of tomorrow | `PDPASA_DUIDAvailability`, every half hour |
| Availability for the coming week | `STPASA_DUIDAvailability`, every hour |
| Outages out to three years | `MTPASA_DUIDAvailability`, Monday to Saturday |

Every start, stop and moved return date is added to `history.csv`.

## Settings it needs

- **Public repository**, because free accounts can't have a website or a wait timer on a private one.
- **Pages** set to deploy from the `main` branch, `/ (root)`.
- **Environments**, `ten-minute-wait`: a wait timer of 10 minutes. This is what spaces the refreshes. Without it, each refresh runs once and stops.

## Starting and stopping

- **If it stops updating:** open the Actions tab, choose Refresh, and press Run workflow. GitHub's own timer also tries to restart it twice an hour.
- **To stop it for good:** in the same place, open the menu beside Run workflow and choose Disable workflow, then cancel the run that is waiting.

## Change it

- **Units:** edit the list near the top of `scripts/refresh.py`, using AEMO's unit IDs.
- **Page:** everything is in `index.html`.
- **Tests:** `python3 -m unittest discover tests`

## Credits

Data from [AEMO](https://www.nemweb.com.au/REPORTS/CURRENT/). Return dates are the operators' own estimates. This page isn't connected with AEMO or the station operators. The typeface is [B612](https://github.com/polarsys/b612), under the SIL Open Font License (`fonts/OFL.txt`).
