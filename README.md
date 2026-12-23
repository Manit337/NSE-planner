# NSE swing trade planner

Every trading day in the evening, and again at 7 am IST before the next session, a GitHub Action:

1. downloads the latest official NSE bhavcopy and Nifty 50 close,
2. scans the most traded stocks with the setups in `config.json`: price and volume rules, plus company profit growth,
3. sizes each trade to your capital (buy-above price, stop-loss, target, quantity),
4. backtests the same rules as a portfolio against Nifty 50,
5. publishes the planner website on GitHub Pages, and
6. emails you the picks twice: in the evening once NSE has published the day's data, and at 7 am on weekdays (marked "7 am" in the subject).

GitHub starts scheduled runs hours late, so the schedule has many early tries. Extra runs send nothing, and a run that starts between 1:15 am and 7 am waits for 7 am. The evening email usually comes between 8 pm and midnight. `scanner/timing.py` holds these rules.

If a run goes red, open it: the summary page shows the reason in plain words (for example "Email not sent: Gmail refused the login").

For education and research only. This is not investment advice.

## Folders

| Path | What it is |
|---|---|
| `config.json` | Your money settings, stock filters, setups and ranking for the daily scan |
| `scanner/` | The daily job (Python, standard library only): `nse.py` downloads, `fund.py` downloads P/E, profit growth and watch lists, `engine.py` scans and backtests, `timing.py` decides when to email, `run.py` ties it together and sends the email |
| `site/` | The website. `engine.js` is the same engine as `scanner/engine.py`; keep them in step |
| `.github/workflows/daily.yml` | The schedule |
| `artifact/` | The claude.ai version that reads your NSE connectors |

## One-time setup

1. **Create a repository.** Sign in at github.com, choose **New repository**, name it (for example `nse-planner`), make it **Public** (free GitHub Pages needs a public repository), and don't add a README.
2. **Push this folder.** In Terminal, from this folder:
   ```bash
   git remote add origin https://github.com/YOUR-USERNAME/nse-planner.git
   git push -u origin main
   ```
3. **Turn on Pages.** In the repository: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
4. **Create a Gmail app password.** Your Google account needs 2-Step Verification. Then go to myaccount.google.com/apppasswords, create one named "NSE planner", and copy the 16 characters.
5. **Add secrets.** In the repository: **Settings → Secrets and variables → Actions → New repository secret**:
   - `GMAIL_USER`: the Gmail address that sends the email
   - `GMAIL_APP_PASSWORD`: the app password from step 4
   - `MAIL_TO`: where to send the picks (separate several addresses with commas)
   - `CAPITAL` (optional): your real capital, so it isn't visible in the public `config.json`
6. **Run it once.** **Actions → Daily NSE scan → Run workflow**, and tick "Send the email even if today's picks were already emailed". The first run downloads about two years of data and takes 10–20 minutes. Later runs take a couple of minutes.

Your site is then at `https://YOUR-USERNAME.github.io/nse-planner/`.

## Keeping the website private

Free GitHub Pages sites are public, so the daily run encrypts the website's data (picks, backtest and price history) with a key only you have. Anyone who opens the address without the key sees just a lock screen.

1. Make a random key. In Terminal: `openssl rand -hex 24`, and copy what it prints.
2. Save it as the secret `SITE_KEY` (**Settings → Secrets and variables → Actions → New repository secret**).
3. Run the workflow. The **Open the planner** link in the email now ends in `#k=` and the key. The part after `#` is never sent to any server, and the site removes it from the address bar. Each device remembers it after the first visit.

Treat that link like a password: anyone you forward it to can open the planner. To shut everyone out, change `SITE_KEY`: old links stop working and the next email has a new one. **Forget the private link on this device** at the bottom of the site locks one device again. Without `SITE_KEY` the site stays public and each run shows a "Website is public" warning.

The code, `config.json` and the run logs stay public on GitHub. The logs show only counts, never picks or amounts.

## Your trades (capital that follows your results)

Open **My trades** on the website to log what you buy ("I bought this" on a pick fills it in), sell by hand, and add or withdraw money. Each daily run:

- marks a trade sold on the first day after you bought that its stop-loss or target is hit (a day that hits both counts as the stop, like the backtest),
- works out your capital as starting capital + deposits + booked profit, minus costs,
- sizes the picks from it, skips stocks you already hold, and emails your open trades with alerts (time limit reached, no price).

Trades are saved as `journal.enc`, encrypted with AES-256-GCM using your passphrase (PBKDF2, 250,000 rounds). Setup:

1. Pick a passphrase of at least 4 random words and save it as the secret `JOURNAL_KEY`.
2. Make a fine-grained GitHub token for this repository only, with **Contents: Read and write**. The website uses it to save `journal.enc`; it is kept only in your browser.
3. On the website, enter both under **My trades**, press **Open my trades** and enter your starting capital.

Once it is set up, put placeholders back in `config.json` (`capital` 500000, `invested` 0, `open` 0): the journal overrides them. Saving trades adds commits to GitHub, so press **Fetch origin** in GitHub Desktop before pushing your own changes.

## Changing the rules

On the website, edit setups under **Your rules**, scan to check them, then open **Use these rules for the daily email**, copy the config and paste it over `config.json` on GitHub (pencil icon → paste → Commit). The next run uses it.

## Fundamentals

`scanner/fund.py` reads NSE's daily P/E and surveillance files, one per week since May 2024 (when the P/E archive starts). They give three values you can use in any condition:

- **Profit growth in a year, %** (`epsg`): earnings per share over the last 4 quarters against a year earlier. Not known, so never true, for loss-making companies and those listed for less than about a year.
- **P/E** (`pe`): not known for loss-making companies.
- **On an NSE watch list** (`watch`): 1 for GSM, ASM, ESM, insolvency, default, high pledging or losses.

Both setups need profit growth above 25%. Watch lists and announced results dates are shown as warnings on each pick. NSE has no simple file for debt or sales growth, so those are not checked. Backtests of the growth rule only start in about May 2025, when a year of P/E history exists.

## Running it on your Mac

```bash
python3 scanner/run.py
```

This writes the website to `out/` and an `email-preview.html`. It emails only if `GMAIL_USER`, `GMAIL_APP_PASSWORD` and `MAIL_TO` are set. If Python reports `CERTIFICATE_VERIFY_FAILED`, run it as `SSL_CERT_FILE=/etc/ssl/cert.pem python3 scanner/run.py`.

To view the site locally: `python3 -m http.server 8765 --directory out`, then open http://127.0.0.1:8765.

## If NSE blocks GitHub

NSE sometimes refuses downloads from cloud servers. If the Action fails at "Updating NSE data" with 403 errors, run `scanner/run.py` from your Mac on a schedule instead and push `out/` to Pages, or ask Claude to set that up.
