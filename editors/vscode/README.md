# blindlint for VS Code

Checks your LaTeX paper with [blindlint](https://github.com/longvandt/blindlint) each time you save, and
shows what it finds in the editor and the Problems panel: author names and emails left in a double-blind submission,
links that reveal who you are, a template in camera-ready mode, numbers that no longer match your result files, a
symbol used before it is defined, and more. Everything runs on your computer; nothing is uploaded.

## Setup

1. Install the checker (Python 3.10 or newer):

   ```bash
   pip install git+https://github.com/longvandt/blindlint
   ```

2. Install this extension and open the folder that holds your paper. Save a `.tex` file, or run
   **blindlint: Check paper** from the Command Palette. The status bar shows the number of errors and warnings;
   click it to check again.

3. Optional: put a `blindlint.toml` next to your paper with the venue and the names that must not appear:

   ```toml
   venue = "iclr"
   identity = ["Your Name", "Your University", "your-github-handle"]
   ```

## Settings

| Setting | Default | What it does |
|---|---|---|
| `blindlint.executable` | `blindlint` | The command to run. Set a full path if `blindlint` is in a virtual environment. |
| `blindlint.paper` | empty | The main `.tex` file, the paper folder or the PDF, relative to the workspace. Empty: the workspace folder. |
| `blindlint.venue` | empty | Venue rules, such as `iclr`, `neurips`, `acl`. Empty: `venue` from `blindlint.toml`. |
| `blindlint.args` | `[]` | More arguments for `blindlint check`, such as `["--ignore", "NUM005"]`. |
| `blindlint.runOnSave` | `true` | Check on every save of a `.tex`, `.bib`, `.sty` or `blindlint.toml` file. |
| `blindlint.showNotes` | `false` | Also show notes, such as the page count. |

Problems found in a PDF (its metadata, a page over the limit) have no line in your source, so they are listed in the
**blindlint** output panel instead.
