# Images and PDFs

## In short

The model can look at images: screenshots, photos, charts, diagrams and the
pages of a PDF. It reads the text in them, small print in an ordinary
screenshot included, and it reads tables and charts. For that the server needs
the model's vision part, a separate 0.9 GB file called a projector (`mmproj`),
in `~/models` ([Getting vision](#getting-vision)). Without it, every request
that holds an image fails.

You show the model an image by pasting it into the session, or by naming a file
and asking about it, which makes the model open it with its Read tool. It can
also look at images it made itself, such as a plot it drew to check a result.
Each image becomes about 1,000–1,100 tokens of context and takes about 20
seconds to encode on the processor. An image already in the conversation is not
encoded again on later turns.

Not everything with a picture in it gets through:

| You show it | What the model gets |
|---|---|
| a PNG, JPEG, GIF or WebP file, or a pasted image | the image, scaled to about one megapixel. Of a GIF, the first frame |
| a PDF read whole | a refusal that tells it to use `pdftotext` or pages. Without that check it would get only the PDF's name and size, as the server drops the PDF without an error |
| PDF pages, named: "read pages 1–3 of report.pdf" | each page as an image, at most 20 per read |
| a BMP or TIFF file | refused as a binary file. Convert it to PNG first |
| an SVG file | its XML source, not the picture |
| the plots in a Jupyter notebook | left out. Save the figure as a PNG |
| the images on a web page (`web_fetch`) | none: the search server returns the page's text |
| audio or video | nothing: Claude Code cannot send either. A video's frames can be extracted and read as images |

Small print in a large screenshot is where it goes wrong quietly. A 4K
screenshot reaches the model at about a third of its size, and lines 12 pixels
tall came back with wrong characters, given as confidently as the right ones.
Show one window, or a cropped part, rather than the whole screen.

The model reads images but does not draw them. It can write code that draws (a
matplotlib figure, an SVG, a Graphviz diagram), render it to PNG and look at
the result.

| Option | Default | Other choices | When |
|---|---|---|---|
| `LOCAL_MMPROJ` | the projector in `~/models` made for the model | a file name or path. `0`: text only | server start |
| `LOCAL_MMPROJ_DEVICE` | `cpu` | `gpu`: images are encoded on the graphics card, in ~1 GB of the VRAM the expert layers use | server start |
| Image tokens | 1024 per image | `--image-min-tokens` and `--image-max-tokens` in `LOCAL_LLAMA_ARGS` | server start |

These apply when the server starts, so close the sessions using it and run
`local-claude stop` first. `local-claude status` has a `vision:` line. The rest
of this page covers getting vision, showing images, what happens to an image on
its way to the model, what it reads well and badly, PDFs, other formats, the
cost in context, privacy, and every option.

What this page describes was checked on 28 December 2026 with Claude Code
2.1.346, llama.cpp b13030 (CUDA) and a Q4_K_M fine-tune of Qwen4-35B-A3B with
Qwen4's own projector, on made-up images, one run per check; where something
was not tried, the text says so. Other models, builds and versions may behave
differently.

## Getting vision

Qwen4-35B-A3B and Qwen3.6-35B-A3B can see, but their vision part ships as a
separate file. Download the one for your model:

```bash
local-claude pull unsloth/Qwen4-35B-A3B-GGUF mmproj-BF16.gguf \
  db3ccef727493272bd338ca87a3e186caaf5fe442118de1c561f7e07ac15a70e
# Qwen3.6's:
local-claude pull unsloth/Qwen3.6-35B-A3B-GGUF mmproj-F16.gguf \
  8971ee4f331ff0a4c609374f32984b3d4e6dc086c0aa35f1d637fad1829e887f
```

Each is 0.9 GB. The launcher finds the file in `~/models` by itself, but a
server that is already running needs a restart (`local-claude stop`, when no
session uses it). The start line then ends in `+vision(mmproj-BF16.gguf)`, and
`local-claude status` says `vision: on`. With several projectors in
`~/models`, the launcher loads the one whose metadata names the model, and
never one made for another model; `LOCAL_MMPROJ` picks one by name.

Take F16 or BF16, not F32, which doubles the file for precision the vision part
does not need. For Qwen4 take BF16: Unsloth calls both models' F16 projector
`mmproj-F16.gguf`, so Qwen4's would land on top of Qwen3.6's, and the
downloader, finding a complete file of the same size, could skip it.

Other models that can see ship a projector the same way; only the two Qwen
models were tried here. Without a projector the model is text-only: the server
rejects every request holding an image ("image input is not supported"), which
Claude Code shows as an API error, and the launcher warns at the start.
`LOCAL_MMPROJ=0` keeps the model text-only without the warning.

## Showing the model an image

- **Paste it.** Copy an image, a screenshot for instance, and press Ctrl+V in
  the session. If Claude Code reports that it has no clipboard tool, install
  `wl-clipboard` (Wayland desktops) or `xclip` (X11). Pasting was not tried
  here, as the checks ran without a desktop.
- **Name a file.** Type its path, or drag the file into the terminal, which
  types the path for you, and ask about it: "what is wrong in
  /tmp/screenshot.png?". The path stays text in your message; the model opens
  the file with its Read tool.
- **Let it look at its own output.** "Plot the loss curve and check that it
  looks right": the model saves a PNG and reads it. The same works for anything
  a command can turn into an image, such as a web page shot with headless
  Chromium, a diagram rendered by Graphviz, or a PDF page rendered by
  `pdftoppm`.
- **Ask for PDF pages**: "read pages 2–4 of report.pdf". See [PDFs](#pdfs).

## What happens to an image

Claude Code sends the image itself, inside the request. PNG, JPEG, GIF and
WebP pass unchanged, except that an image longer than 2000 pixels on its longer
side is shrunk to 2000: a 3840×2160 screenshot arrives as 2000×1125. The server
hands the image to the projector, which scales it again, keeping its shape, to
about one megapixel. The launcher sets both the smallest and the largest size
to 1024 image tokens, each covering a patch of 32×32 pixels, so a small icon is
enlarged, a screenshot is reduced, and every image costs about the same:
1,000–1,100 tokens, a little more for a very wide or tall one. The projector
runs on the processor and took 18–20 seconds per image here. Its output enters
the context next to the text, and the model reads both together.

The 1024 is a compromise. With fewer tokens, Qwen3.6 misread large text in a
small image, and llama.cpp itself warns that Qwen's vision models need 1024.
With more, a 1080p screenshot at its full ~2,040 tokens crashed llama.cpp b10988
with a CUDA illegal memory access, while 1,536 still worked. More tokens would
let the model read finer print, at the cost of context and encoding time; the
crash has not been retried with newer builds.

An image stays in the conversation, so it is sent again with every later
request, but the server's prompt cache already holds it: the same request a
second time took 0.1 seconds instead of 18. It is encoded again only if the
server has dropped the conversation from its cache, which another long session
in between can cause.

## What it reads well, and what it misreads

These spot checks used made-up images, with reasoning off and one run each:

| Image | Asked | Result |
|---|---|---|
| 1920×1080, lines of text 40 down to 8 pixels tall | six codes such as `K7Q-41X` | all six right |
| 3840×2160, lines 40 down to 10 pixels, sent as Claude Code sends it (2000×1125) | five codes | the 40, 24 and 16 pixel lines right; 12 and 10 wrong, without saying so |
| a line chart with two series | title, axis labels, peak value, month where one line overtakes the other | all right |
| a table of 45 rows in 13-pixel text, 1920×1080 | two cells, by row number | both right |
| a PDF page as Claude Code renders it, in 11-point text | five facts from the body text | all right |

What decides is how tall the text is in the image the model gets, after the
scaling to about one megapixel. In these checks, text that ended up about 6
pixels tall was read, and text about 4 pixels tall was guessed. A full-HD
screenshot of ordinary interface text is therefore fine, while on a 4K screen
anything smaller than about 16 pixels is lost. For fine print:

- show one window rather than the whole screen;
- crop the part that matters, or ask the model to crop it with a script and
  read the crop;
- for text you can copy, paste the text instead: it is exact, and far cheaper.

## PDFs

A PDF read without naming pages would reach the model empty. Claude Code sends
it as a PDF document, which Anthropic's own models read directly; llama-server
does not know that kind of content and drops it without an error. The model
would get only a line such as `PDF file read: report.pdf (9.6KB)`, and could
say that it cannot see the content, or invent it. (Claude Code itself refuses
to read a PDF of more than 10 pages whole, so this concerns the shorter ones.)

So local sessions check each Read before it runs (`hooks/pdf_pages.py`): a PDF
read whole is refused, and the refusal tells the model what works instead. It
shows in the session as `PreToolUse:Read hook error: local-claude: a PDF read
whole reaches this local model empty…`; that is the check, not a fault. In a
test session the model went straight on to `pdftotext` and answered from the
text. The two ways that work:

- **Pages as images.** Ask for pages: "read pages 1–3 of report.pdf". Claude
  Code renders each page with `pdftoppm` (part of poppler-utils) at about 100
  dots per inch, at most 20 pages per read, and the model sees the layout,
  figures and scans. Each page costs an image's ~1,050 tokens and ~20 seconds,
  so 20 pages take about 21,000 tokens and 7 minutes.
- **Text.** For a PDF that is mostly text, `pdftotext report.pdf -` (also
  poppler-utils) gives the exact text in a second, with no encoding. Ask the
  model to use it.

`LOCAL_PDF_PAGES=0` turns the check off, for a server that can read PDF
documents.

## Other formats and media

- **BMP and TIFF** are refused by Read as binary files. Convert them first, for
  example with `ffmpeg -i scan.tiff scan.png`.
- **SVG** is read as XML source. To see the picture, render it to PNG first
  (with `rsvg-convert`, Inkscape or headless Chromium).
- **GIF**: the model sees only the first frame.
- **Jupyter notebooks**: Read shows the cells and text outputs, but left a
  plot output out as "too large to include". Save the figure as a PNG and read
  that.
- **Video**: llama.cpp could take video for Qwen4, but Claude Code has no way to
  send it. Extract frames and read the ones you need, each an image:
  `ffmpeg -i clip.mp4 -vf fps=1/10 frame_%03d.png` saves one frame per 10
  seconds.
- **Audio**: not possible. The projector has no audio part, and Claude Code
  cannot send audio either.
- **Images on web pages**: `web_fetch` returns a page's text. The model can
  download an image with a command (the egress guard asks first if the host is
  not on its allow list) and read the file.

## Cost in context

Each image takes about 1,050 tokens. So 50 images are about 50,000 tokens, half
of what fits before Claude Code summarises the conversation, at about 100,000
tokens ([CLAUDE-CODE.md](CLAUDE-CODE.md#tools-and-room)). A text answer the model can read is usually
cheaper: a page of text is a few hundred tokens and needs no encoding.

## Privacy

Images stay on the machine like the rest of the conversation. Claude Code sends
them inside the request to the local server, and nothing fetches them from
elsewhere: llama-server would download an image given as a web address, but
Claude Code always sends the image itself. The server log keeps no images. The
transcript does: with the default `LOCAL_STORAGE=separate`, every image the
model has seen is stored in full in the session's transcript under
`~/.local-claude/claude/projects/` (checked for images read from files).
`LOCAL_STORAGE=none` keeps no transcript ([PRIVACY.md](PRIVACY.md)).

## Options

| Option | Default | Other values | When |
|---|---|---|---|
| `LOCAL_MMPROJ` | the one `mmproj*.gguf` in `~/models` whose metadata names the model | a path, or a file name in `~/models`. `0`: text only, without the warning that images will fail | server start |
| `LOCAL_MMPROJ_DEVICE` | `cpu` | `gpu`: images are encoded on the graphics card. It needs ~1 GB of VRAM, so fewer expert layers fit on an 8 GB card and text gets slower; not measured | server start |
| `LOCAL_PDF_PAGES` | `1`: a PDF read whole is refused, with a hint to use `pdftotext` or pages ([PDFs](#pdfs)) | `0`: the read goes through, and the PDF reaches the model empty | each session |
| Image tokens | 1024 per image (`--image-min-tokens 1024 --image-max-tokens 1024`) | `LOCAL_LLAMA_ARGS="--image-min-tokens N --image-max-tokens N"`, which comes later and wins. Fewer: faster, but large text in small images was misread. More: finer print, but ~2,040 crashed b10988 ([above](#what-happens-to-an-image)) | server start |
