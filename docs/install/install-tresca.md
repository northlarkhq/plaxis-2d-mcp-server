# Install the PLAXIS 2D extension for Claude: with Tresca

**You need:** Windows, PLAXIS 2D 2024 or later, Claude Desktop, internet the first time.

Tresca downloads the files, checks them and hands them to Claude Desktop. Prefer to install the files yourself?
See [install-direct.md](install-direct.md) instead.

---

## Step 1. Switch on PLAXIS's scripting servers

### PLAXIS 2D Input

**1.1** Open PLAXIS 2D Input. Menu **Expert > Configure remote scripting server…**

![Input: Expert menu](images/plaxis-01-input-expert-menu.png)

**1.2** Port **10000**. Type a password and write it down. Click **Start server**.

![Input: port and password](images/plaxis-02-input-dialog.png)

**1.3** Check: the title bar says **SERVER ACTIVE on port 10000**. Click **Close**.

![Input: server running](images/plaxis-03-input-running.png)

### PLAXIS 2D Output

**1.4** Open PLAXIS 2D Output from the Start menu. Menu **Expert > Configure remote scripting server…**

![Output: Expert menu](images/plaxis-04-output-expert-menu.png)

**1.5** Port **10001** (not 10000). Type a password. Click **Start server**.

![Output: port and password](images/plaxis-05-output-dialog.png)

**1.6** Check: the title bar says **SERVER ACTIVE on port 10001**. Click **Close**.

![Output: server running](images/plaxis-06-output-running.png)

> **Every time you start PLAXIS:** if the title bar does not say **SERVER ACTIVE**, repeat step 1.

---

## Step 2. Get Tresca (once)

Pick **one** way.

**From the Microsoft Store:** search **Tresca** (by Northlark). Click **Get**, then **Open**.

![Tresca in the Microsoft Store](images/tresca-00a-store.png)

**From the website:** open [tresca.app/download](https://tresca.app/download/). Click **Download for Windows** and run
*Tresca Installer.exe*.

![tresca.app download page](images/tresca-00b-website.png)

The installer fetches Tresca from the Microsoft Store by itself, then opens it.

![Tresca installer](images/tresca-00c-installer.png)

---

## Step 3. Add the extension

**3.1** In Tresca: **MCP servers**, search **PLAXIS**. Click the card.

![Search PLAXIS](images/tresca-01-search.png)

**3.2** Click **Add to Claude Desktop**.

![PLAXIS 2D MCP Server listing](images/tresca-02-listing.png)

**3.3** Claude Desktop opens. Tresca waits for you there.

![Almost there](images/tresca-03-almost-there.png)

**3.4** In Claude Desktop, click **Install**.

![Extension preview](images/claude-04-preview.png)

**3.5** Click **Install** again.

![Confirm install](images/claude-05-confirm-install.png)

**3.6** Enter the ports and passwords **from step 1**. Leave *Working folder* as it is. Click **Save**.

![Settings](images/claude-06-settings.png)

**3.7** Click **Save** again.

![Confirm settings](images/claude-07-confirm-save.png)

**3.8** It installs switched off. Click **Disabled**…

![Disabled](images/claude-08-disabled.png)

**3.9** …so it shows **Enabled**.

![Enabled](images/claude-09-enabled.png)

**3.10** Back in Tresca: it shows **Added**.

![Added](images/tresca-04-added.png)

---

## Step 4. Add the skill

**4.1** In Tresca: **Skills**, search **plaxis**. Click **plaxis-2d**.

![Skills](images/tresca-05-skills.png)

**4.2** Click **Add to Claude Desktop**.

![plaxis-2d skill listing](images/tresca-06-skill-listing.png)

**4.3** In Claude Desktop, the skill is already chosen. Click **Upload**.

![Ready to upload](images/skill-05-ready.png)

**4.4** Tresca waits for Claude to sync (up to 20 minutes). To finish now: **quit Claude Desktop** (right-click its
icon by the clock > **Quit**) and open it again.

![Waiting for sync](images/tresca-07-skill-waiting.png)

**4.5** Tresca shows **Added**.

![Skill added](images/tresca-08-skill-added.png)

---

## Step 5. Test it

With PLAXIS Input and Output open and **SERVER ACTIVE** (step 1), start a new chat in Claude Desktop and send:

> Check that you can connect to PLAXIS Input and Output

![Connection test](images/test-01-connection.png)

### If it does not connect

| Claude says | Do this |
|---|---|
| PLAXIS not running / no server | Open PLAXIS; repeat step 1 until the title bar says **SERVER ACTIVE** |
| Wrong password | Claude Desktop: **Plugins** (left sidebar) > **PLAXIS 2D** > **Settings**: retype the password exactly as in PLAXIS |
| Wrong port | Same ports in PLAXIS and in **PLAXIS 2D > Settings** (10000 Input, 10001 Output) |
| No PLAXIS tools in the chat | Claude Desktop: **Plugins** (left sidebar) > **PLAXIS 2D**: switch to **Enabled** |
