# find-me-a-client

**Type "find me a client" and get one offer that's ready to send.**

It finds a local business with a website problem you can fix, builds a working sample of the fix, and writes the message. You review it and send it yourself.

<img src="docs/before-and-after.png" width="560" alt="Two phones side by side. Before: a restaurant menu too small to read. After: the same menu, easy to read, with a button to call.">

*Casa Marisol is a made-up restaurant. The tool took both pictures and made this card.*

## Install

In Claude Code:

```bash
claude plugin marketplace add rsakthik/find-me-a-client
claude plugin install find-me-a-client@find-me-a-client
```

Then start Claude Code in any folder and say **"find me a client"**.

In another AI tool that supports skills, copy the `skills/find-me-a-client` folder into its skills folder. Only Claude Code's plugin format has been checked so far.

You need Python 3.10 or newer, and Chrome or Edge. There's nothing else to install, no account and no key.

## What you get

1. **The problem, with proof.** Such as "98% of the text shows below 11 pixels on a phone".
2. **A working sample** of the fix.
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
- **Make bulk lists.** It prepares one offer at a time.
- **Promise you income.** It helps you make a better first impression. The rest is up to you and them.

Follow the rules for business email where you and the business are.

## Try the example

```bash
cd examples/casa-marisol/live-site && python3 -m http.server 8123 --bind 127.0.0.1
```

In a second terminal, from the main folder:

```bash
FMC_ALLOW_PRIVATE=1 python3 skills/find-me-a-client/scripts/fmc.py gate examples/casa-marisol/offer
```

`FMC_ALLOW_PRIVATE` lets the tool open a site on your own computer. It normally refuses to.

## Where it stands

This is a first version for people who build or fix websites. Businesses come from OpenStreetMap, which is free but can be out of date, so always open the site yourself before you write.

Your work stays in a `find-me-a-client` folder on your computer. The tool contacts OpenStreetMap's servers and the websites it checks. Your AI tool sees what it reads, as usual.

## Tests

```bash
python3 -m unittest discover -s tests
```

## Credits

The business finder and website check are adapted from [LeadHound](https://github.com/kalidatuna/leadhound) by kalidatuna. MIT license, the same as this project. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
