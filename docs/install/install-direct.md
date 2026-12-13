# Install the PLAXIS 2D extension for Claude: directly

**You need:** Windows, PLAXIS 2D 2024 or later, Claude Desktop, internet the first time.

**Download** from the [releases page](https://github.com/northlarkhq/plaxis-2d-mcp-server/releases):

- `plaxis-2d-<version>.mcpb` (the extension)
- `plaxis-2d-skill.zip` (the skill)

Prefer Tresca? See [install-tresca.md](install-tresca.md) instead.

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

## Step 2. Install the extension

**2.1** In Claude Desktop: **Settings > Extensions** (under *Desktop app*). Click **Advanced settings**.

![Extensions page](images/claude-01-extensions.png)

**2.2** Click **Install extension**.

![Install extension button](images/claude-02-advanced-settings.png)

**2.3** Pick the `.mcpb` file. Click **Preview**.

![Choose the .mcpb file](images/claude-03-choose-mcpb.png)

**2.4** Click **Install**.

![Extension preview](images/claude-04-preview.png)

**2.5** Click **Install** again.

![Confirm install](images/claude-05-confirm-install.png)

**2.6** Enter the ports and passwords **from step 1**. Leave *Working folder* as it is. Click **Save**.

![Settings](images/claude-06-settings.png)

**2.7** Click **Save** again.

![Confirm settings](images/claude-07-confirm-save.png)

**2.8** It installs switched off. Click **Disabled**…

![Disabled](images/claude-08-disabled.png)

**2.9** …so it shows **Enabled**.

![Enabled](images/claude-09-enabled.png)

---

## Step 3. Install the skill

**3.1** In the left sidebar: **Plugins**. Click **Add**.

![Plugins page](images/skill-01-plugins.png)

**3.2** Click **Upload plugin**.

![Upload plugin](images/skill-02-upload-plugin.png)

**3.3** Click **browse**.

![Upload page](images/skill-03-upload-page.png)

**3.4** Pick `plaxis-2d-skill.zip`. Click **Open**.

![Choose the zip](images/skill-04-choose-zip.png)

**3.5** Click **Upload**.

![Ready to upload](images/skill-05-ready.png)

**3.6** Done: it shows **Added**.

![Skill added](images/skill-06-added.png)

---

## Step 4. Test it

With PLAXIS Input and Output open and **SERVER ACTIVE** (step 1), start a new chat in Claude Desktop and send:

> Check that you can connect to PLAXIS Input and Output

![Connection test](images/test-01-connection.png)

### If it does not connect

| Claude says | Do this |
|---|---|
| PLAXIS not running / no server | Open PLAXIS; repeat step 1 until the title bar says **SERVER ACTIVE** |
| Wrong password | **Plugins** (left sidebar) > **PLAXIS 2D** > **Settings**: retype the password exactly as in PLAXIS |
| Wrong port | Same ports in PLAXIS and in **PLAXIS 2D > Settings** (10000 Input, 10001 Output) |
| No PLAXIS tools in the chat | **Plugins** (left sidebar) > **PLAXIS 2D**: switch to **Enabled** |
