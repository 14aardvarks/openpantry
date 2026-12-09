# openPantry

Your own ingredient and recipe database. Scan a product, check the numbers, build recipes, and publish both into OpenNutrition's "Mine".

## Run

Image: `ghcr.io/14aardvarks/openpantry:latest`. Mount `/data`. Put it behind Authentik forward auth (Traefik `authentik@file`).

Environment (all optional): `PANTRY_PUBLIC_URL` (for example `https://openpantry.14aardvarks.com`, needed for Authentik sign-in links), `PANTRY_COOKIE_SECURE=1`, `PANTRY_SECRET` (encryption key for saved secrets, otherwise one is created in `/data`).

First visit creates the admin. Everything else is set in Admin.

## Authentik sign-in

Create an OAuth2/OpenID provider with redirect `https://openpantry.14aardvarks.com/auth/oidc/callback`, scopes openid, email, profile, and a groups claim. Enter issuer, client id and secret in Admin, press Test. Members of the `admin` group become admins; the `user` group may sign in. Turn off password sign-in only after SSO works.

## Publishing to OpenNutrition

Create a limited database role instead of using the app's own login:

```sql
create role openpantry login password 'CHANGE_ME';
grant connect on database opennutrition to openpantry;
grant usage on schema public to openpantry;
grant select, insert, update, delete on foods, food_barcodes, recipes, recipe_ingredients to openpantry;
grant select on users to openpantry;
```

Put its connection string in Admin. Publishing checks the schema first, does a dry run by default, writes in one transaction, and saves a JSON backup of existing "Mine" foods before the very first write. Use the backup call before updating OpenNutrition (`POST /api/publish/backup`), and `GET /api/publish/pull` to read back what you published after an upgrade.

## Mealie sync

openPantry owns the nutrition numbers. In Admin set the Mealie address and an API token. On the Recipes page, Preview Sync shows what would happen, and Sync Now does it:

- New Mealie recipes are imported and their ingredient lines matched to your pantry. A match you save once is remembered for every later recipe with that ingredient.
- A recipe with any unmatched line or missing amount is marked "needs matching" and Mealie is left untouched.
- A complete recipe gets its per-serving numbers written into Mealie's nutrition block, is tagged `openpantry`, and is published to OpenNutrition.
- Edits in Mealie (ingredients, servings, or hand-edited numbers) trigger a recheck on the next sync. openPantry's own writes do not.
- Set `Auto Sync With Mealie` to 1 in Admin to run this in the background (default every 15 minutes).

## Tests

`pip install -r requirements.txt pytest && pytest`. Set `PANTRY_TEST_PG` to a scratch Postgres to run the publishing tests.
