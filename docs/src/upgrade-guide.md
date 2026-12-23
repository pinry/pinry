Upgrade Guide
---------------------

This doc is about how you should do to upgrade specified version to next version.

Generally, you should have no extra action to take if you use our docker version
if we haven't written notes for it.

If you meet some errors which include `no such table`, please have a try to run migrations in docker:
```
# out of docker
docker exec -it <your-container-id> bash
# in docker
python manage.py migrate 
```

How to get the current version with source code:
```
git tag
```
The first line of output is our latest version of code.


# v2.1.17 -> v2.2.1
v2.2.0 was only tagged and has no Docker image. Do not use it: filtering pins
by user, tag or board does not work, and login fails behind HTTPS proxies.

This release upgrades the underlying stack: Django 2.2 (end-of-life) to Django
5.2 LTS, Pillow 9 to 11, Django REST Framework to 3.18, and the runtime to
Python 3.10+ (the Docker image now runs Python 3.12 on Debian bookworm).
Back up your data directory first: the database is migrated on start.

Check these before you upgrade:

+ **HTTPS reverse proxy**: login and posting now require that Pinry knows its
  public address. Your proxy should pass the original host and scheme, for
  nginx: `proxy_set_header Host $http_host;` and
  `proxy_set_header X-Forwarded-Proto $scheme;`. If you cannot change the proxy
  and get `403 Forbidden`, add
  `CSRF_TRUSTED_ORIGINS = ["https://your-pinry-domain"]` to `local_settings.py`.
+ **External database**: Django 5.2 needs PostgreSQL 14+, MySQL 8.0.11+ or
  MariaDB 10.5+.
+ **Oracle**: the image ships `oracledb` instead of `cx-Oracle`.

If you run from source, recreate your virtualenv on Python 3.10+, reinstall
dependencies (`pip install -r requirements.txt`), then run
`python manage.py migrate`.

The API documentation now uses drf-spectacular. The interactive docs stay at
`/api/v2/docs/`, and the raw OpenAPI schema is served at `/api/v2/schema/`.


# v2.1.16 -> v2.1.17
v2.1.16 and earlier have stored cross-site scripting (XSS) issues: a signed-in
user (by default anyone can sign up) could make JavaScript run in the browser
of anyone who viewed their pin, including unauthenticated visitors of the
public home feed. That script runs as the viewer and can read their API token,
so it could take over accounts, including admins'. Upgrading is recommended.

- A pin description turned URLs into links in a way that did not escape double
  quotes, so a crafted description could break out of the link and add its own
  attributes (such as an event handler) to the page. Descriptions are now
  escaped fully and links are built so a description can no longer break out.
  Thanks to Batorshikh Gombojav ([@orshih6](https://github.com/orshih6)),
  Efe Çam ([@the-arma-of-owl](https://github.com/the-arma-of-owl)),
  Nuryudi ([@bakayaroww](https://github.com/bakayaroww)),
  Wang ([@arwangpopularr](https://github.com/arwangpopularr)) and
  F1Security Team HLML ([@HLMLSAMDO](https://github.com/HLMLSAMDO)) for
  reporting it.
- Creating a pin from a URL kept the file extension from that URL, so a file
  that is both a valid image and valid HTML (a polyglot) hosted at a `.html`
  URL was stored as `.html` and served as a web page. The stored extension now
  comes from the image's real format, never from the URL, and the bundled
  nginx serves `/media` with `X-Content-Type-Options: nosniff` and a
  sandboxing `Content-Security-Policy` so a stray file cannot run script.
  Thanks to Efe Çam ([@the-arma-of-owl](https://github.com/the-arma-of-owl)),
  Nuryudi ([@bakayaroww](https://github.com/bakayaroww)) and
  F1Security Team HLML ([@HLMLSAMDO](https://github.com/HLMLSAMDO)).
- A pin's source (`referer`) and image URL (`url`) fields accepted
  `javascript:` and other non-web links, which ran when the link was clicked.
  Only `http` and `https` links are accepted now, and the interface ignores any
  other scheme when it renders a link. Thanks to
  Nuryudi ([@bakayaroww](https://github.com/bakayaroww)).

The unauthenticated email disclosure that was fixed in v2.1.16 was reported by
Hiếu Nguyễn ([@hieuPenguinnn](https://github.com/hieuPenguinnn)) and
Efe Çam ([@the-arma-of-owl](https://github.com/the-arma-of-owl)); thank you.

There is no database migration. Source installs should rebuild the frontend.
Files uploaded before this release keep their stored names; if an image was
saved with an HTML-ish extension before upgrading and you want it renamed,
delete and re-create that pin.

# v2.1.15 -> v2.1.16
v2.1.15 and earlier have security issues that let anyone, without signing in,
see data they should not:

- A public board showed its first pin as the cover even if that pin was
  private, with the pin's description, links and image URLs. This also
  happened when someone added your public pin to their own public board and
  you made the pin private later. Thanks to nsqk6
  ([https://github.com/nsqk6](https://github.com/nsqk6)) for reporting it.
- The API returned the email address of every user who submitted a pin or a
  board, and of any user looked up by name on the profile page. Avatars still
  use Gravatar, so the `gravatar` field (the MD5 hash of the email) stays
  public; it can confirm a guessed email address.
- Listing the pins of a board by its ID worked for private boards too, showing
  which public pins they hold.

Since v2.1.16 board covers skip pins the viewer may not see, a user's email is
only returned to the user themselves (`null` for everyone else), and the pins
of a private board are only listed for its owner. Board owners can now remove
pins that became private from their boards.

Image files are still served to anyone who has their URL, so the URLs of
private pins that were exposed before the upgrade still work. If that matters
to you, delete those pins: deleting a pin deletes its image files when no other
pin uses them.

There is no database migration.

# v2.1.14 -> v2.1.15
v2.1.14 and earlier have a security issue (SSRF): creating a pin from a URL
made the server download any URL, so any signed-in user (by default anyone can
sign up) could make the server request `localhost`, hosts on its private
network or cloud metadata services, find out which of them answer, and save
any image they serve as a pin. Thanks to Buse Berren ÜNAL for reporting it.

Since v2.1.15 the server only downloads pin images from public addresses, and
checks every redirect. Pins from public image URLs, including ones that
redirect to a CDN, work as before; existing pins are not changed.

If you create pins from images on your own network (for example a NAS at
`192.168.1.20`), allow that network in your `local_settings.py`
(Docker: `/data/local_settings.py`) and restart Pinry:
```
IMAGE_FETCH_ALLOWED_NETWORKS = ["192.168.1.0/24"]
```
Only allow networks you trust every user of your instance to reach. Refused
URLs answer "Cannot fetch image from this URL."; the server log says why.

Downloads are now limited to 20 seconds (`IMAGE_FETCH_TIMEOUT`) and 50 MB
(`IMAGE_FETCH_MAX_BYTES`).

If you set `HTTP_PROXY`/`HTTPS_PROXY` for Pinry, Pinry now resolves image
host names itself before using the proxy, so it needs working DNS. The check
applies to the address Pinry resolves, not to what the proxy connects to; make
sure the proxy itself cannot reach internal hosts.

Public addresses are always allowed, including the server's own public IPv4 or
IPv6 address. Do not rely on Pinry to protect services that listen on those
addresses; firewall them from the server itself or bind them to `localhost`.

There is no database migration. If you cannot upgrade yet, set
`ALLOW_NEW_REGISTRATIONS = False` so only users you trust can create pins.

# v2.1.13 -> v2.1.14
v2.1.13 and earlier have security issues: a user could create a pin from
another user's image by its ID, which made it possible to publish the image of
someone else's private pin, or to delete someone else's pin by deleting their
own pin that shared the image.

v2.1.14 adds a database migration. The docker image now applies migrations on
every start. If you run Pinry without docker, run it after upgrading:
```
python manage.py migrate
```

# v2.1.6 -> v2.1.7
v2.1.6 has a security issue which may cause unauthorized token-read.
If you upgrade your instance from v2.1.6 to v2.1.7, you could go into 
docker and run following command to reset tokens.
```
python manage.py users_reset_tokens
```

# v2.0.2 -> v2.1.0
Main breaking changes:

+  Upgrade `django 1` to django `2.2 LTS`

How to:

If you use non-docker version, you should change your web-server config to add a new
alias for `media file path` (where to store images).

Please add following config to your nginx config in `server` block:
```
location /media {
    alias /path/to/static/media;
    expires max;
    access_log off;
}
```
