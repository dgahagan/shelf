# RomM integration

Shelf can catalogue digital game availability from a RomM server without treating a ROM as the same thing as a physical cartridge or disc.

## Configure

Open **Settings → Integrations → RomM** and provide:

- **RomM URL** — the URL Shelf itself can reach, such as a Docker/LAN address.
- **Browser URL** — optional; use the reverse-proxy/public address if it differs from the server URL.
- **Client API token** — stored encrypted at rest. Leaving the field blank keeps the saved token while the RomM URL stays the same.

Use **Test Connection** before loading platforms.

**A new RomM URL needs the token again.** Shelf sends the saved token only to the saved address. To test or save a different address, enter the token too. Without it, Shelf contacts nothing and saves nothing. You can also tick **Remove saved token** and save the new address without one.

## Platforms

After syncing, use [Browse's RomM platform filter](user-guide/romm-platform-filter.md)
to select a saved provider platform ID without another server request.

Choose **Manage Platforms** after saving a working connection. Every RomM platform can be included or excluded from Shelf.

Known IGDB platform identities are mapped onto Shelf's existing platform slugs. Unknown RomM platforms receive a deterministic Shelf-compatible slug and are registered when an item from that platform is imported.

## Digital and physical games

RomM is treated as a digital holding, not as a physical location.

The stable RomM ROM id is the automatic integration identity. Shelf deliberately does not attach a RomM game to an existing physical game because the title and platform happen to match. This prevents a digital ROM from silently taking over a cartridge/disc catalogue record.

Consequently:

- RomM sync never assigns a room/shelf location or creates a physical copy;
- physical and RomM-backed editions can coexist safely;
- explicit Related Media linking can connect them later when the user knows they belong together.

## Sync and covers

**Sync Now** streams ROMs from every included platform using bounded pages, retry handling and repeated-page protection. Settings shows progress as items are created or refreshed.

If an imported game has no local cover, Shelf may fetch RomM-provided artwork. Shelf downloads a cover only from the configured RomM URL: the scheme, host name and port must all match. The API token goes with that request, so it never reaches another server.

If RomM is behind a proxy and gives `http://` cover links while its address in Shelf is `https://`, its games get no covers. Set RomM or the proxy so that the links use the same address.

## Open in RomM

Items backed by RomM get a compact **Open in RomM** action on the main item card. The action uses the optional Browser URL when configured, keeping Docker-internal addresses out of browser links. It also shows in the row of each of the item's other editions.

The same action appears on a RomM game's card in **Browse** as a small **RomM ↗** badge, so a game can be launched without opening its item page first. To see only what came from RomM, set Browse's **Source** filter to RomM — the games keep bulk select, list view, column choices and sorting, because they are ordinary Browse results.
