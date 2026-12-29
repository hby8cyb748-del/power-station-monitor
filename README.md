# Power station units

A live web page showing every generator and battery that AEMO meters in NSW, Queensland, Victoria, South Australia and Tasmania: what each unit is making, whether it is running, limited or out, and when it is due back. You choose favourites, and they make up the dashboard.

**Page:** https://hby8cyb748-del.github.io/power-station-monitor/

## Reading it

Everything is grey while it runs normally. Colour means something is up: red for an outage that wasn't planned, amber for limited. Any of your units that is out or limited gets a lit window at the top of the dashboard with the date it's due back. For a planned outage the window is white. A window that has just come on flashes.

Choose a unit anywhere on the page to see its last 24 hours, its outages and what has changed. **Bars** and **Table** show the same units either way, and the page remembers which you used last.

## Favourites

Open **All generators** and tap a star. A station's star takes in all its units. Open a station and pick a unit to star just that one. Favourites are saved in the browser, so each device has its own. **Copy link for another device**, under the bars on the dashboard, makes a link that carries them across.

Until someone chooses, the dashboard shows Bayswater, Eraring, Vales Point, Mt Piper, Callide, Kogan Creek, Millmerran, Swanbank E and Wivenhoe. A note points to the full list until it has been opened once.

## How it stays current

GitHub runs `.github/workflows/refresh.yml`, which reads AEMO's public files, works out each unit's status, and saves the result on the `data` branch. It then waits ten minutes and starts itself again. The page checks for new figures every minute while it is open. Nothing else is involved, and there is nothing to pay for or sign in to.

| What | AEMO file |
|---|---|
| Output now | `Dispatch_SCADA`, every 5 minutes |
| Availability to the end of tomorrow | `PDPASA_DUIDAvailability`, every half hour |
| Availability for the coming week | `STPASA_DUIDAvailability`, every hour |
| Outages out to three years | `MTPASA_DUIDAvailability`, Monday to Saturday |
| Names, companies, fuels and sizes | AEMO's register in the monthly data archive |

Wind and solar farms don't report availability to AEMO, so they have output but no return dates.

The `data` branch only ever holds the latest copy:

| File | What's in it |
|---|---|
| `units.json` | Who's who: station, company, state, fuel, size |
| `now.json` | Each unit's output and status, and recent changes |
| `outages.json` | Every outage and limit that is listed |
| `traces.json` | The last 24 hours of output, every 20 minutes |
| `state.json` | What the script remembers between runs |

Once a day, the day's starts, stops and moved return dates are added to `history.csv`. Starts and stops are kept for coal units and for gas units of 200 MW or more, and outages for everything of 50 MW or more except batteries.

## Settings it needs

- **Public repository**, because free accounts can't have a website or a wait timer on a private one.
- **Pages** set to deploy from the `main` branch, `/ (root)`.
- **Environments**, `ten-minute-wait`: a wait timer of 10 minutes. This is what spaces the refreshes. Without it, each refresh runs once and stops.

## Starting and stopping

- **If it stops updating:** open the Actions tab, choose Refresh, and press Run workflow. GitHub's own timer also tries to restart it twice an hour.
- **To stop it for good:** in the same place, open the menu beside Run workflow and choose Disable workflow, then cancel the run that is waiting.

## Change it

- **Page:** everything is in `index.html`. Its colours are at the top, in `:root`, once for light and once for dark. A page that is already open loads the new version when you come back to it. The favourites to start with are in `FIRST`, near the top of its script.
- **Names:** new generators appear by themselves. To fix a name that AEMO's register has wrong, add it to `STATION_NAMES` in `scripts/refresh.py` and raise `READER` by one.
- **Tests:** `python3 -m unittest discover tests`
- **Trying things out:** changes pushed to a branch called `next` are tested and run once, and saved to `data-next` instead of `data`.

## Credits

Data from [AEMO](https://www.nemweb.com.au/REPORTS/CURRENT/). Return dates are the operators' own estimates. This page isn't connected with AEMO or the station operators. The typeface is [B612](https://github.com/polarsys/b612), under the SIL Open Font License (`fonts/OFL.txt`).
