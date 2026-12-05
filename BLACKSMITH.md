# Calibre-Blacksmith

A fork of [Calibre-Web](https://github.com/janeczku/calibre-web) with one extra feature: when it sends a book to
your Kindle (or other eReader email), it applies your calibre **metadata plugboards** for the `email` destination,
just like calibre desktop does.

Typical use: books arrive on the Kindle as **`Series #3: Title`**, or plain **`Title`** if they aren't in a
series. Your library isn't touched. Only the copy that gets emailed is changed.

It runs on its own, for example in Docker on a NAS. It does **not** need calibre installed, and your computer
doesn't need to be on.

## 1. Create the plugboard (once, in calibre desktop)

Plugboards are stored in the library's `metadata.db`. Create this one once from any computer that can open the
library (for example over the NAS share):

1. calibre → *Preferences* → *Import/export* → **Metadata plugboards**
2. **Format**: `epub` (or *any format*) **Device**: `email` → *New*
3. Source template: `{series}{series_index:| #|: }{title}`  → Destination field: `title`
4. *Save plugboard* → *Apply*

How that template works: `{series_index:| #|: }` only prints ` #3: ` when the book has a series. Otherwise it
prints nothing, so the result is just the title. Some examples:

| Book | Sent as |
|---|---|
| *The Way of Kings*, Stormlight Archive #1 | `The Stormlight Archive #1: The Way of Kings` |
| *Dune*, no series | `Dune` |
| Series index 2.5 | `Some Series #2.5: Title` |

Changes take effect right away. There's nothing to restart.

**Why the file name matters:** Amazon's email service builds the Kindle title from the attachment's *file name*
and ignores the title inside the EPUB (the author still comes from inside the book). So for `@kindle.com`
addresses, Blacksmith names the attachment after the plugboard's title, which is what calibre does too. Without a
plugboard, it uses the plain book title, so Amazon doesn't show "Title - Author" as the title.

## 2. What runs where

| | Without calibre (`:latest`) | With calibre (`:latest-calibre`, or *Path to Calibre binaries* set) |
|---|---|---|
| EPUB, basic templates (`{field}`, `{field:fmt\|prefix\|suffix}`) | ✅ built in | ✅ |
| Template functions, `program:` mode, custom columns `#col` | ❌ book sent unchanged, logged | ✅ evaluated by calibre |
| MOBI / AZW3 | ❌ sent unchanged | ✅ |
| Format conversion, cover/metadata embedding | ❌ (same as Calibre-Web) | ✅ |

Supported destination fields for EPUB: `title`, `authors`, `title_sort`, `publisher`, `comments`, `tags`,
`series`, `series_index`. Amazon's Send-to-Kindle only accepts EPUB by email now, so EPUB is the case that
matters.

If anything goes wrong (an unsupported template, a broken file), the book is sent unchanged and the reason is
written to the log. Sending never fails because of a plugboard.

## 3. Run it on a NAS

Use the [`docker-compose.yml`](docker-compose.yml) in this repo. Mount the folder that contains `metadata.db` at
`/books` and a settings folder at `/config`. On first start, log in with `admin` / `admin123`, set the library
path to `/books`, then set up email under *Admin → Edit Email Server Settings*.

**Coming from `linuxserver/calibre-web`?** It uses the same `/config` and `/books` layout. Point this image at
your existing config folder and your users, settings and Kindle addresses carry over.

**Using it away from home:** this is a normal web app on port 8083. The simplest secure option is
[Tailscale](https://tailscale.com) on the NAS and on your phone. You can also put it behind your NAS's reverse
proxy with HTTPS, for example Synology *Login Portal → Reverse Proxy*.

## 4. Staying in sync with official Calibre-Web

- **`Blacksmith - sync with official Calibre-Web`** runs every night. It merges `janeczku/calibre-web` master,
  runs the plugboard tests and pushes. The image is then rebuilt and published to
  `ghcr.io/<you>/calibre-blacksmith:latest`.
- If a merge ever conflicts, nothing is pushed. Your running image keeps working, and an issue is opened in the
  repo telling you which files conflicted.
- To keep conflicts unlikely, all of Blacksmith's code lives in new files (`cps/blacksmith/`, `Dockerfile`,
  `docker/`, `.github/workflows/blacksmith-*`). The only edit to an upstream file is two lines in
  `cps/tasks/mail.py`.
- Calibre-Web's built-in *Update* button is switched off in the image, because it would install upstream over
  the fork and remove the plugboard support. To update, pull the new image (Watchtower can do this
  automatically, or use your NAS's "update image" button).

## Development

```
pip install -r requirements.txt pytest
python -m pytest cps/blacksmith/tests
```
