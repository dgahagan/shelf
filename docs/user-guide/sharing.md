# Sharing (public links)

Settings → Data → **Sharing** creates public, read-only links — no login
needed by the viewer. The library's owner creates and revokes them. A link
shows the library it was made in, and nothing from any other library on the
server.

> This page is about public links. To let someone **sign in** to your library
> as a member, use the **Sharing** page in the account menu instead, which
> manages members and invites. See [Libraries & members](libraries-and-sharing.md).

| Link type | Shows |
|---|---|
| **Wishlist** | Your wishlist items: title, author, cover, series. For gift ideas |
| **Collection** | Your owned items, same fields. For "what do you have?" |

A wishlist link shows no gift claims, and nobody can claim through it. To let
chosen people claim presents in secret, use
[gift ideas](wishlist-and-store-mode.md#gift-ideas) instead.

What a link **never** shows: locations, loans, values, notes, ISBNs, tags,
reading status, ratings, [journal entries](journal.md), or anything about users. It's a cover wall with titles.

A link never shows an item marked
[**Owners and members only**](users-and-roles.md#private-items) either. The
item is missing from the list and from the count, and its cover does not load
through the link. That holds whoever opens the link, even an owner who is
signed in.

## Properties

- URLs carry an unguessable 128-bit token (`/share/<token>`).
- Pages are `noindex` so search engines skip them, and rate-limited per IP.
- Covers on a shared page come through the link itself
  (`/share/<token>/cover/<id>`), and only for items the link shows. A link
  cannot fetch the cover of anything outside its list, an item in Trash, a
  private item, or any other cover in your library — those stay behind sign-in. The cover
  requests do not count against the page's rate limit, so a long page loads
  every cover.
- A shared page is light or dark as the visitor's own device is set. The theme
  you chose for your account does not reach it.
- **Revoke** any link from the same card; the URL dies immediately. Create a
  new one whenever you like.
- When you create a link you can choose an expiry: **Never** (the default),
  7 days, 30 days, 90 days or 1 year. An expired link answers exactly like a
  revoked one, so whoever has the URL sees "Not found". An expiry cannot be
  changed: to give a link longer life, make a new one.
- The card lists every link you have not revoked, expired ones included.
  An expired link is marked **Expired** and stays listed until you revoke it.
  Each row says who made the link and when it expires, in UTC. A link made
  before Shelf recorded its maker, or whose maker's account was deleted,
  shows no name.
- Links are live: the page reflects your library at view time, so a
  wishlist link you sent in November is still right in December, unless it
  has expired.
- A long list is split into pages of 500, with **Previous** and **Next**
  links above and below the covers. Every item is reachable from the one
  link, and the count at the top is the whole list, not the page. A page
  number past the end shows the last page, so a link to a later page keeps
  working as the list shrinks.
- With Sharing turned off in Settings → **Features**, every link answers
  "Not found" until you turn it back on. The links are kept, and they work
  again as soon as Sharing is on. Meanwhile the **Sharing** card still lists
  them, but cannot create, copy, open or revoke one.

## Outside the LAN

A share link is only useful if the recipient can reach your server. If
Shelf is LAN-only, the usual answers are a reverse proxy with a real
certificate for just this host, or a tunnel (Cloudflare Tunnel, Tailscale
Funnel) — see [HTTPS & reverse proxy](../https-and-reverse-proxy.md). The
self-signed certificate will make a recipient's browser complain, so a real
cert matters more for sharing than for your own use.

Under a URL sub-path (`SHELF_BASE_PATH`) the copied link includes the
prefix. Behind Home Assistant ingress it opens only for people signed in to
Home Assistant, because ingress controls access to everything under it.
