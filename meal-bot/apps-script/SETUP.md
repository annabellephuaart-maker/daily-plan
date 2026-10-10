# Set up the meal bot on Google (free, always on)

The bot runs on Google Apps Script, inside a Google Sheet. It's free, it's always on,
and nothing needs to run on your computer. Every meal you log also shows up in the
Sheet.

Do this once, in a browser on your Mac (about 15 minutes). You need the bot token from
@BotFather.

## 1. Create the Sheet and open the script editor
1. Go to **sheets.new**. A new blank Google Sheet opens.
2. Click the title at the top left (it says "Untitled spreadsheet") and rename it
   **Meal Tracker**.
3. In the menu, click **Extensions → Apps Script**. A code editor opens in a new tab.

## 2. Paste the code
1. In another tab, open the code on GitHub:
   `github.com/annabellephuaart-maker/daily-plan` → switch the branch to
   `claude/telegram-meal-tracker-bot-67qgmw` → open `meal-bot/apps-script/Code.gs`.
2. Click the **Copy raw file** button (two overlapping squares, top right of the code).
3. Go back to the Apps Script tab. Click into the editor, press **⌘A** to select
   everything that's there, then **⌘V** to paste.
4. Near the top, replace `PASTE_YOUR_BOT_TOKEN_HERE` with your bot token. Keep the
   quotes around it: `const BOT_TOKEN = '7412345678:AAH...';`
5. Press **⌘S** to save.

## 3. Check the time zone
1. Click the **⚙️ Project Settings** gear in the left sidebar.
2. Under **Time zone**, choose yours, e.g. **(GMT+08:00) Singapore**.

## 4. Deploy it as a web app
1. Click the blue **Deploy** button (top right) → **New deployment**.
2. Click the ⚙️ next to "Select type" → **Web app**.
3. Set **Execute as: Me** and **Who has access: Anyone**, then click **Deploy**.
4. Click **Authorize access** and pick your Google account.
   - Google will say *"Google hasn't verified this app"*. That's normal, because it's
     your own script. Click **Advanced** → **Go to Untitled project (unsafe)** → **Allow**.
5. Copy the **Web app URL** (it starts with `https://script.google.com/macros/s/…`)
   and click **Done**.

## 5. Connect it to Telegram
1. Click **< > Editor** in the left sidebar to go back to the code.
2. Replace `PASTE_YOUR_WEB_APP_URL_HERE` with the URL you just copied, keeping the
   quotes. Press **⌘S**.
3. In the toolbar above the code there's a dropdown showing a function name. Pick
   **setup**, then click **▶ Run**.
4. The Execution log at the bottom should say **"✅ All set! … send /start to @yourbot"**.
   Switching back to the Sheet, you'll also see new tabs: Profiles, Meals, Exercise,
   Foods, Chats.

## 6. Start using it in Telegram
1. Create a group with your partner and add your bot (search for its username).
2. Each of you sends one line, filled in with your own details:
   `/setup female 30 165 62 light 500`
   (sex, age, height in cm, weight in kg, activity, daily deficit).
3. Log meals by sending a photo with a caption, or a message starting with `+`:
   - `+ 450 30 40 15` → kcal, protein, carbs, fat
   - `+ chicken rice, kopi c` → the bot looks the food up
4. Send `/help` any time to see every command.

Only the first 2 people who run `/setup` can use the bot. Anyone else is ignored.

---

### If something goes wrong
- **The bot doesn't reply:** in the editor, pick **checkWebhook** in the dropdown and
  click **▶ Run**. The log shows Telegram's last error. Send that to Claude.
- **You changed the code later:** go to **Deploy → Manage deployments → ✏️ (edit) →
  Version: New version → Deploy**. The URL stays the same.
- **Wrong numbers for a food:** edit its row in the **Foods** tab of the Sheet. Changes
  apply straight away.
- **Fix a logged meal:** reply to the bot's meal message, or edit the row in the
  **Meals** tab.
