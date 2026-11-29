<img src="brand/icon.png" alt="" width="96" align="right">

# Idaho Power for Home Assistant (unofficial)

[![Validate](https://github.com/calabresemic/ha-idaho-power/actions/workflows/validate.yml/badge.svg)](https://github.com/calabresemic/ha-idaho-power/actions/workflows/validate.yml)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories)

Brings your Idaho Power account into Home Assistant: Idaho Power's bill-to-date estimate, balance and
due date, recent bills and payments, and the **meter-read dates** from your latest bill, so you can
reset tiered-pricing meters on the exact day your billing cycle starts.

> **Not affiliated with Idaho Power.** This integration signs in to the My Account website the same
> way your browser does and reads the JSON it uses. That is not a published API, so it can break when
> Idaho Power changes their site. Polling is gentle (every 3 hours). "Idaho Power" and its logo are
> trademarks of Idaho Power Company.

## Install

### HACS (recommended)
1. HACS → ⋮ → **Custom repositories** → add `https://github.com/calabresemic/ha-idaho-power`, type **Integration**.
2. Install **Idaho Power**, then restart Home Assistant.

### Manual
Copy `custom_components/idaho_power` to `/config/custom_components/idaho_power`, then restart.

## Set up
**Settings → Devices & services → Add integration → Idaho Power**, then sign in with your My Account
email and password.

**Two-step verification:** if your account uses an authenticator app, setup asks for the current
6-digit code next. The integration ticks Idaho Power's "remember this device" option and keeps that
cookie, so the regular polls don't need codes. When Idaho Power forgets the device, or your password
changes, Home Assistant raises a **Repairs** notice: leave the password blank to keep it, then enter a
fresh code.

## Entities
One **Idaho Power** device per account:

| Entity | What it is |
|---|---|
| Bill to date | Idaho Power's own estimate for the current cycle |
| Next bill estimate (low / high) | Idaho Power's predicted range for the next bill |
| Balance due · Due date | From your account |
| Last bill · Last bill date | Most recent bill |
| Same month last year | Bill amount a year earlier |
| Last payment · Last payment date | Most recent payment |
| Billing period start · Last meter read · Next meter read | Read from the latest bill PDF |
| Past due (problem) · AutoPay | Account status |

## Tier meters on the real billing cycle, with Schedule 01 pricing
Idaho Power prints a *Next Read Date* on every bill, and a new cycle starts the day after it.
[`examples/idaho_power_package.yaml`](examples/idaho_power_package.yaml) is one package with:

- a YAML tariff `utility_meter` (six season/tier tariffs, **no `cycle`**), fed in kWh;
- an automation that switches season and tier (0–800 / 801–2,000 / 2,000+ kWh);
- an automation that resets the meters at 00:00 the day after *Next meter read*;
- template sensors pricing each kWh on Residential Schedule 01 (tiers, PCA/FCA, franchise fee,
  Energy Efficiency rider, kWh tax, BPA credit) for the Energy dashboard, plus a running bill estimate.

Point its `source` at your own whole-home energy sensor; edit the rates every June.

## Troubleshooting
Sign-in failures log a step-by-step trace at WARNING level: pages, redirects, form-field and cookie
**names** only, never passwords, codes or tokens. For more detail:

```yaml
logger:
  logs:
    custom_components.idaho_power: debug
```
