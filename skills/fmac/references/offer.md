# What goes in an offer

Make one folder per business, such as `find-me-a-client/casa-marisol/`:

```text
offer.json          the facts
message.txt         what the user will send
sample/index.html   the working sample
before.png          from "check --shot"
after.png           made by the gate
checks.json         made by the gate
```

## offer.json

```json
{
  "business": "Casa Marisol",
  "id": "node/123456",
  "url": "https://example.com/menu",
  "problem": "phone_tiny_text",
  "claim": "On a phone, the menu shrinks until most people have to zoom in to read it.",
  "evidence": "98% of the text shows below 11 pixels.",
  "price": 450,
  "currency": "USD",
  "days": 2,
  "included": ["The new menu, added to the current website"],
  "sample": "sample/index.html",
  "signature": "Sam Rivera, freelance web developer"
}
```

`id` comes from `find`. Use the web address when the user gave you a website. `url` must be the page with the problem, because the gate opens it again.

## Problems the gate can confirm

| Code | What it means |
| --- | --- |
| `phone_tiny_text` | Most text is too small to read on a phone |
| `phone_sideways` | The page is wider than a phone |
| `not_for_phones` | No phone setup, so the desktop page is shrunk |
| `menu_pdf` | The menu is a PDF |
| `broken_links` | Links on the page lead nowhere |
| `error_page`, `down`, `certificate`, `not_secure` | The site fails to open or shows a warning |
| `no_contact` | No clear way to get in touch |
| `old_year` | The footer shows an old year. Weak on its own |
| `no_website` | Nothing to measure. Add `"confirmed"` and say how you searched |

`down` and `certificate` can be caused by the user's own connection. Ask the user to open the site before you rely on them.

## The sample

- One HTML file that opens without a server and works at 390 pixels wide.
- Say on the page that it is a sample and not the business's website.
- Add `<meta name="robots" content="noindex">`.
- Use their words, dishes, services and prices. Do not invent any. Leave out their photos and logo.
- No forms that ask for passwords or card numbers. No tracking.
- Make it look designed for this business. See [design.md](design.md).
- Text at 15 pixels or more, buttons at least 44 pixels tall.

## The message

The gate fails a message that:

- is under 30 or over 150 words, or leaves out the business's name or the price
- does not say the fix is a sample
- does not promise not to write again
- has a blank left in it, such as `[name]`
- uses a number that is not in `offer.json`
- makes a claim we cannot back up, such as "guaranteed", "losing customers" or "rank first"

Keep it plain. No flattery and no pressure. A good order is: what you saw, what you made, the price and time, one question, the way out, the name.
