<p align="center">
  <img src="cps/blacksmith/static/img/logo.svg" alt="Calibre-Blacksmith logo" width="128" height="128">
</p>

<h1 align="center">Calibre-Blacksmith</h1>

<p align="center">
  A self-hosted web library for your calibre books that sends them to your Kindle exactly how you want them named.
</p>

<p align="center">
  <img src="docs/screenshot.png" alt="Calibre-Blacksmith with the Dracula theme" width="800">
</p>

Calibre-Blacksmith is a fork of [Calibre-Web](https://github.com/janeczku/calibre-web). You get everything
Calibre-Web does (browse, search, read in the browser, download, send to eReader, OPDS, Kobo sync, multiple
users), plus:

- **Calibre metadata plugboards when emailing books.** Books arrive on your Kindle as
  `Series #3: Title`, or just `Title` when they aren't in a series. Your library files are never changed:
  only the copy that gets emailed.
- **Kindle titles that actually stick.** Amazon takes the Kindle title from the attachment's *file name*, not
  from inside the book, so Blacksmith names the attachment after the plugboard title, the same way calibre does.
- **No calibre needed.** It runs on its own, for example in Docker on a NAS. Your computer doesn't need to be on.
- **A [Dracula](https://draculatheme.com) dark theme**, on by default.
- **Several libraries, combined per user** (like Plex or Jellyfin). Each user picks which libraries they see,
  and every book shows which library it's from.
- **Group series into one tile**: optional fanned-out covers for each series, which open the series.
- **Sort by series like calibre**: by series name, then book number, on the home page, author pages and search
  results.
- **Invite links and a guided Send to Kindle setup**: send someone a one-time link; they pick a password and
  are walked through connecting their Kindle. If your sending address changes, they're told to approve the new one.
- **Stays current with official Calibre-Web.** A nightly job merges upstream changes, tests them and rebuilds
  the Docker image.

## Quick start (Docker)

```yaml
services:
  calibre-blacksmith:
    image: ghcr.io/arabidbuffalo/calibre-blacksmith:latest
    container_name: calibre-blacksmith
    environment:
      - PUID=1000            # user that owns your library folder
      - PGID=1000
      - TZ=America/Chicago
    volumes:
      - /path/to/calibre-blacksmith/config:/config
      - "/path/to/Calibre Library:/books:ro"   # folder containing metadata.db; :ro = read-only
    ports:
      - "8083:8083"
    restart: unless-stopped
```

1. `docker compose up -d`, then open `http://<your-server>:8083`.
2. Sign in with **admin** / **admin123** and change the password straight away.
3. Set the library location to `/books`.
4. Under *Admin → Edit Email Server Settings*, add the account books are sent from. Add your Kindle address
   under your user profile. In your Amazon account, add the sending address to the
   *Approved Personal Document E-mail List*.

Image tags:

- **`:latest`** is small and needs no calibre.
- **`:latest-calibre`** also includes calibre, for format conversion, embedding covers, MOBI/AZW3 plugboards
  and template functions.

**Coming from `linuxserver/calibre-web`?** It uses the same `/config` and `/books` layout. Point Blacksmith at
your existing config folder and your users, settings and Kindle addresses carry over.

**Read-only library:** with `:ro`, browsing, reading, downloading and sending all work. Editing book details,
uploading and converting need write access. Admin settings will show "DB is not Writeable", which is expected.

**Using it away from home:** [Tailscale](https://tailscale.com) on the server and your phone is the simplest
secure option. A reverse proxy with HTTPS also works.

## Series titles on your Kindle

Plugboards live inside your library's `metadata.db`, so you create them once in calibre desktop, from any
computer that can open the library:

1. calibre → *Preferences* → *Import/export* → **Metadata plugboards**
2. **Format**: `epub` (or *any format*), **Device**: `email` → *New*
3. Source template `{series}{series_index:| #|: }{title}` → destination field `title`
4. *Save plugboard* → *Apply*

| Book | Arrives on the Kindle as |
|---|---|
| *The Way of Kings*, Stormlight Archive #1 | `The Stormlight Archive #1: The Way of Kings` |
| *Dune*, no series | `Dune` |
| Series index 2.5 | `Some Series #2.5: Title` |

`{series_index:| #|: }` only prints ` #3: ` when the book has a series, so books without one get the plain title.
Changes take effect immediately.

calibre's `program:` mode works too. This one gives `Harry Potter (Book 06): Harry Potter and the Half-Blood Prince`,
keeps titles that already end in a number or Roman numeral (`Rocky IV`) as they are, and leaves books without a
series alone:

```
program:
    if $series == '' then
        $title
    else
        if contains($title, '(^|[^a-z0-9])(I|II|III|IV|V|VI|VII|VIII|IX|X|XI|XII|XIII|XIV|XV|XVI|XVII|XVIII|XIX|XX|[0-9]+)[ ]*$', 'yes', '') then
            $title
        else
            strcat($series, ' (Book ', format_number($series_index, '{0:0>2.0f}'), '): ', $title)
        fi
    fi
```

<details>
<summary>What works with and without calibre</summary>

| | `:latest` (no calibre) | `:latest-calibre` |
|---|---|---|
| Basic templates (`{field}`, `{field:fmt\|prefix\|suffix}`) | ✅ | ✅ |
| `program:` templates: `if/elif/else`, variables, `&&` `\|\|` `!`, comparisons, arithmetic, and `strcat`, `contains`, `test`, `ifempty`, `re`, `format_number`, `switch`, `list_item`, `substr`, `shorten`, `uppercase`, `lowercase` and more | ✅ | ✅ |
| `for` loops, `def`, stored templates, `python:` templates, custom columns `#col`, other functions | ❌ sent unchanged, logged | ✅ |
| MOBI / AZW3 file contents | ❌ only the attachment name changes | ✅ |
| Format conversion, embedding covers | ❌ | ✅ |

Supported EPUB destination fields: `title`, `authors`, `title_sort`, `publisher`, `comments`, `tags`,
`series`, `series_index`.

If anything goes wrong, the book is sent unchanged and the reason is written to the log. A plugboard never stops
a book from being sent.
</details>

## Several libraries

Mount each calibre library into the container:

```yaml
    volumes:
      - /path/to/calibre-blacksmith/config:/config
      - "/volume1/books/Family Library:/books:ro"
      - "/volume1/books/Second Library:/books2:ro"
```

Then, as admin, open **Libraries** in the top bar and add `/books2` with a name such as *Kids' Library*. Folders
containing a calibre library under `/books`, `/libraries`, `/data` or `/media` are suggested automatically.

- The library you already had stays as the first one, with its read status, shelves, downloads and Kobo sync
  history intact.
- Everyone opens **Libraries** and ticks the libraries they want. Their book lists, search, authors, series and
  OPDS then cover just those, combined into one list. New libraries are shown to everyone until they untick them.
- Each book shows its library's name under it, so if both libraries have *1984* you'll see both, each one
  labelled.
- Rename or remove libraries at any time. Removing one never touches its files.
- Changes made in calibre appear within a minute. **Rescan now** updates straight away.
- Sending to Kindle uses your main (first) library's plugboard for every library. A library that has its own
  email plugboard uses that one instead.
- While several libraries are combined, the web view is read-only. Edit book details and add books in calibre.
  Custom columns are taken from the first library only.

How it works: Blacksmith merges the libraries into a combined, read-only catalogue in
`/config/blacksmith/combined` and points calibre-web at it. calibre-web itself is unchanged, so updates from
upstream keep merging cleanly.

## Sort by series

Book lists have two extra sort buttons at the end of the row (a stack icon with A→Z or Z→A). They sort by series,
using calibre's series sort name so "The Lord of the Rings" files under L, then by book number. As in calibre, A→Z
lists books without a series first (in title order) and Z→A lists them last. Your choice is remembered per view, like the other sort
buttons. calibre-web hides the sort buttons on narrow phone screens, but a sort chosen on a larger screen is still
used there.

## Group series

The stack button at the end of the sort buttons folds every series into a single tile: the first three covers fanned
out, a folder badge with the number of books you can see, and the series name. Tap the tile to open the
series in order. With the title sort, a series tile is filed under its series name, not under book 1's title. Books without a series show as usual. It's off until you switch it on, and each person's choice is
remembered. It applies to the home page and to author, publisher, tag, language and rating lists. If you can't see
book 1 (it's in a library you've unticked, for example), the first book you can see stands in for it.

## Guided Send to Kindle setup

Anyone without a Kindle address gets a banner on their home page and a **Set up Send to Kindle** button on book
pages (calibre-web otherwise hides the Send button completely). The guide walks through finding the Kindle's
address, approving this library's sending address at Amazon (shown with a Copy button), and saving the address.
Once it's saved, the banner and the setup button disappear and the normal **Send to eReader** button shows.
"Not now" hides the banner. The guide stays at `/blacksmith/kindle-setup`. Once a Kindle address is saved,
**Send me a test book** mails a one-page "Welcome" book, so people can check that Amazon accepts it.

The address people are asked to approve is always the *From* address in *Admin → Edit Email Server Settings*
(or the Gmail account, if you connected Gmail). Nothing is built in. If you change it, everyone who already
set up their Kindle sees a banner with the new address, a Copy button and **I've added it**, until they confirm.

## Invite links

*Admin → Invite Someone* makes a one-time link. Add a name or note if you like (only you see it),
then choose which libraries they'll see, what they may do (download and send, read in the browser, make shelves,
change their password) and how long the link works (1 to 30 days). Send the link by text or email; on phones and iPads there's a **Share** button.

The person opens it, picks a username and password, and lands in the Send to Kindle guide already signed in.
Links work once, can be cancelled while unused, and never grant admin rights. Used, expired and cancelled
links are listed under *Recent* for 30 days. Invites are stored in `/config/blacksmith/invites.json`.
Invite links need the standard login (not LDAP).

## Require a new password

On *Admin → Add New User* or a user's edit page, tick **Ask for a new password next time they sign in** (for
example after giving someone a temporary password). Until they choose a new one, every page takes them to a
"Choose a new password" screen; the new password must differ from the old one and follow your password policy.
Untick it to cancel. OPDS readers and Kobo sync keep working in the meantime.

## Theme

The Dracula theme is selected automatically on first start. To switch, go to *Admin → Edit UI Configuration →
View Configuration → Theme*, where you can choose **Dracula (Blacksmith)**, Standard or caliBlur. The colors
follow the [Dracula specification](https://draculatheme.com/spec).

## How it stays up to date

Blacksmith follows **official Calibre-Web releases**, not every change on Calibre-Web's development branch:

- Every night, **Blacksmith - sync with official Calibre-Web** checks for a new Calibre-Web release (for example
  0.6.28). If there is one, it merges it, runs the tests, pushes, and rebuilds the Docker image.
- Between releases it looks for changes on Calibre-Web's development branch that seem to be **security fixes** or
  **calibre compatibility** changes (for example a fix for a new calibre version). If it finds any, it keeps a
  GitHub issue called *Upstream fixes to review* up to date with the list. To pull some in early, open Actions →
  *Blacksmith - sync with official Calibre-Web* → *Run workflow* and paste their commit ids into **pick**. They're
  tested and the image is rebuilt.
- If a merge conflicts or a test fails, nothing is pushed and an issue is opened instead. Your running copy keeps
  working.
- Blacksmith's code lives in its own files (`cps/blacksmith/`, `Dockerfile`, `docker/`,
  `.github/workflows/blacksmith-*`). Only a few lines in `cps/tasks/mail.py` and `cps/main.py` touch upstream
  code. This README is always kept in place of upstream's (see `.gitattributes`).
- Calibre-Web's built-in *Update* button is disabled in the image, because it would replace Blacksmith with
  upstream. Update by pulling the new image instead (your NAS's update button or Watchtower).

## Development

```
pip install -r requirements.txt pytest
python -m pytest cps/blacksmith/tests
python cps.py          # http://localhost:8083
```

## Credits and license

Calibre-Blacksmith is built on [Calibre-Web](https://github.com/janeczku/calibre-web) by janeczku and its
contributors, which is a fork of [library](https://github.com/mutschler/calibreserver). It uses
[calibre](https://calibre-ebook.com) by Kovid Goyal for book formats and plugboards, and colors from
[Dracula](https://draculatheme.com).

Licensed under the GNU General Public License v3, like Calibre-Web. See [LICENSE](LICENSE).
