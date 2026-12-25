# find-me-a-client

**Type `/fmac` pick from three businesses, and get an offer that's ready to send.**

[Website](https://rsakthik.github.io/find-me-a-client/) · [Install](#install) · [Examples](#examples) · [Things to say](#things-to-say)

It finds local businesses with a website problem you can fix. You pick one, and it builds a working sample of the fix, and writes the message. You review it and send it yourself.

<img src="docs/examples/casa-marisol/card.png" width="560" alt="Two phones side by side. Before: a restaurant menu too small to read. After: the same menu, easy to read, with a button to call.">

*Casa Marisol is a made-up restaurant. The tool took both pictures and made this card.*

## Install

You need [Claude Code](https://code.claude.com/docs/en/setup), [Python 3.10 or newer](https://www.python.org/downloads/), and Chrome or Edge. There's no other account or key.

In PowerShell or Terminal:

```bash
claude plugin marketplace add rsakthik/find-me-a-client
claude plugin install find-me-a-client@find-me-a-client
```

Then open the folder where you want your offers saved, start Claude, and ask:

```text
claude
> /fmac
```

It asks for your zip or postal code and name, then lets you pick the kind of business, distance and price from a list. In a hurry? Say it all in one line instead:

```text
Find me a client near 78704, restaurants, nearby. I'm Sam, I build websites, $450.
```

**Prefer a download?** [Get the zip file](https://github.com/rsakthik/find-me-a-client/archive/refs/heads/main.zip), unzip it, and copy `skills/fmac` into the `.claude/skills` folder in your user folder. Other AI tools that support skills may work too, but only Claude Code's plugin format has been checked.

**Something wrong?**

| You see | Do this |
| --- | --- |
| `Marketplace file not found` | Check the spelling of `rsakthik/find-me-a-client` |
| `No Chrome or Edge found` | Install one, or set `FMC_BROWSER` to its full path |
| `the map servers are busy` | Say yes to the bigger map, or ask Claude to "set up the bigger map". It doesn't use those servers |
| Python is not found | Install it, then close and reopen the terminal |
| Claude doesn't use the tool | Type `/fmac` |

To update, run `claude plugin marketplace update find-me-a-client`, then `claude plugin update find-me-a-client@find-me-a-client`.

## Examples

The businesses are made up. The pictures come straight from the tool, and every offer passed its checks.

| Restaurant | Dentist | Bakery |
| --- | --- | --- |
| ![A menu too small to read, then the fixed one](docs/examples/casa-marisol/card.png) | ![A page that runs off the screen, then one that fits](docs/examples/brightwater-dental/card.png) | ![A PDF menu, then one you can tap](docs/examples/oak-street-bakery/card.png) |
| The text is too small on a phone. $450, 2 days | The page runs off the side. $600, 3 days | The menu is a PDF. $350, 2 days |
| [Message](examples/casa-marisol/offer/message.txt) | [Message](examples/brightwater-dental/offer/message.txt) | [Message](examples/oak-street-bakery/offer/message.txt) |

## How long it takes

The search aims to show you three businesses in about a minute, and `--seconds` changes that limit. The first search takes a little longer, while the bigger map gets ready. Building the sample and message for the one you pick takes a few more minutes.

If a search runs much longer than that, Claude is probably searching the web by itself. Stop it and type `/fmac`.

## Staying safe

Small business websites get hacked, and some send visitors to gambling or malware pages. The tool:

- never follows a website to a different website
- blocks downloads, and saves pictures instead of page files
- checks for gambling, drug and adult spam, and links that lead somewhere odd
- keeps those businesses off your shortlist, and tells you not to open them
- treats text on a page as information, never as instructions to Claude

It can't catch everything, and it isn't antivirus software. Keep yours on, and don't open a site it warns you about.

## Commands

| Type | What happens |
| --- | --- |
| `/fmac` | Walks you through everything |
| `/fmac search 30060` | Finds three businesses near that zip code |
| `/fmac offer example.com` | Builds the sample, price and message for that website |
| `/fmac track` | Records who replied and who paid, and shows what works |
| `/fmac share` | Makes a before-and-after picture to post, with the name hidden |

If another plugin already uses `/fmac`, type `/find-me-a-client:fmac`.

## Things to say

You don't need the commands. Plain words work too:

- "Find me a client near 78704"
- "Find a dentist within walking distance of 60614"
- "Prepare an offer for example.com"
- "Same area as last time, but bakeries"
- "I sent it", or "they said yes, for $450"
- "What kind of offer gets the most replies?"

## What you get

1. **The problem, with proof.** Such as "98% of the text shows below 11 pixels on a phone".
2. **A working sample** of the fix, designed around that one business.
3. **A price** based on what you usually charge.
4. **A short message** to send.
5. **A before-and-after picture.**

## Every offer has to pass these checks

| Check | Why |
| --- | --- |
| The problem is still there when the site is checked again | You never tell someone about a problem they don't have |
| The sample works on a phone, with no errors | It has to be better than what they have |
| The sample says it's a sample and stays out of search engines | Nobody mistakes it for the real site |
| Every number in the message comes from the offer | Nothing is made up |
| No claims like "you're losing customers" | You can't know that |
| The message promises not to write again | It's an offer, not spam |

## What it won't do

- **Send anything.** There's no send button, on purpose.
- **Make bulk lists.** It shows three businesses and prepares one offer at a time.
- **Promise you income.** It helps you make a better first impression. The rest is up to you and them.

Follow the rules for business email where you and the business are.

## Try the example

```bash
cd examples/casa-marisol/live-site && python3 -m http.server 8123 --bind 127.0.0.1
```

In a second terminal, from the main folder:

```bash
FMC_ALLOW_PRIVATE=1 python3 skills/fmac/scripts/fmc.py gate examples/casa-marisol/offer
```

`FMC_ALLOW_PRIVATE` lets the tool open a site on your own computer. It normally refuses to.

## Where it stands

This is a first version for people who build or fix websites. Businesses come from one of two free maps. Both can be out of date, so always open the site yourself before you write.

| Map | Good to know |
| --- | --- |
| [Overture Maps](https://overturemaps.org/) | Bigger. Around Beech Mountain, NC, it found 58 places to stay with their own website within 5 km. Needs a one-time download of about 80 to 115 MB, which the tool offers on the first run |
| [OpenStreetMap](https://www.openstreetmap.org/copyright) | Needs no download, but it lists fewer businesses and its free servers are often busy. Used when Overture isn't set up or doesn't answer |

The download is [PyArrow](https://arrow.apache.org/docs/python/), which reads Overture's files, plus an index of the map. Both go in `.cache/find-me-a-client` in your user folder and take about 200 MB of disk space. Delete that folder to remove them.

Your work stays in a `find-me-a-client` folder on your computer. The tool contacts OpenStreetMap to look up your place, the map it searches, and the websites it checks. Your AI tool sees what it reads, as usual.

## Tests

```bash
python3 -m unittest discover -s tests
python3 docs/build_examples.py   # remakes the pictures on the website
```

## Contributing

Suggestions are welcome, and the owner reviews every change. See [CONTRIBUTING.md](CONTRIBUTING.md), or [SECURITY.md](SECURITY.md) for a security problem.

## Credits

Places: © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) and [Overture Maps Foundation](https://docs.overturemaps.org/attribution/).

The business finder and website check are adapted from [LeadHound](https://github.com/kalidatuna/leadhound) by kalidatuna. MIT license, the same as this project. The design guide builds on ideas from Anthropic's [frontend-design](https://github.com/anthropics/skills/tree/main/skills/frontend-design) skill. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
