# Data Sources & Clean-Room Provenance

`gridscout-mcp` is an independent, open-source project built exclusively on **publicly available datasets, published regulatory rate schedules, and transparent literature assumptions**. It contains **no proprietary datasets, internal pricing, customer records, or commercial source code**.

## Live Open Datasets Supported (`gridscout-ingest --mode live`)

| Domain | Dataset / API | URL | Format | License / Access Notes |
|---|---|---|---|---|
| Apartment Buildings (MURBs) | City of Toronto – RentSafeTO Registration + Evaluations (joined by `RSN` for exact lat/lon) | https://open.toronto.ca/dataset/apartment-building-registration/ | CKAN CSV (Nominatim cache fallback) | Open Government Licence – Toronto |
| Transit Stops | City of Toronto – Merged GTFS (TTC Routes and Schedules) | https://open.toronto.ca/dataset/merged-gtfs-ttc-routes-and-schedules/ | GTFS ZIP (`stops.txt`) | Open Government Licence – Toronto |
| Existing EV Chargers | NLR (formerly NREL) / NRCan Alternative Fuel Stations API (`country=CA`) | https://developer.nlr.gov/docs/transportation/alt-fuel-stations-v1/ | REST JSON / CSV | Public U.S./Canada shared dataset (free API key or `DEMO_KEY`) |
| Community EV Chargers | Open Charge Map API | https://openchargemap.org/site/develop/api | REST JSON | CC BY 4.0 (free API key recommended) |
| EV Registrations by FSA | Ontario Data Catalogue – Electric Vehicles in Ontario by FSA | https://data.ontario.ca/ | CSV / XLSX / JSON | Open Government Licence – Ontario |
| Census & Boundaries | Statistics Canada 2021 Census Profile API (WDS) & FSA Boundaries (Cat. 92-179-X) | https://www12.statcan.gc.ca/wds-sdw/2021profile-profil2021-eng.cfm | REST JSON / Shapefile | Statistics Canada Open Licence |
| Electricity Tariffs | Ontario Energy Board (OEB) Regulated Price Plan (RPP) | https://www.oeb.ca/ | Versioned JSON (`config/tariffs/`) | Public regulatory schedule (effective Nov 1, 2026) |
| Charging Session Curves (optional) | Mendeley Data – Residential EV Charging from Apartment Buildings (Sørensen, DOI `10.17632/jbks2rcwyj`) | https://data.mendeley.com/datasets/jbks2rcwyj/1 | CSV | Academic open dataset; check dataset attribution terms |

## Offline Demo Dataset (`gridscout-ingest --mode demo`)

For fast, reproducible CI checks and zero-key onboarding, `src/gridscout/ingest/sample_toronto.py` generates a **clearly tagged `SYNTHETIC_DEMO` dataset** of realistic Toronto-area multi-unit residential buildings, TTC-style transit coordinates, nearby EV stations, and FSA EV counts. Every output produced from demo data carries `data_mode: "SYNTHETIC_DEMO"` in its provenance metadata so it is never confused with live municipal records.

## Published Engineering & Cost Assumptions

Default Level 2 hardware, make-ready electrical installation, maintenance, and utilization assumptions in `src/gridscout/config.py` are **transparent, configurable parameters** derived from public ranges (e.g., U.S. DOE/NREL workplace & multi-unit dwelling L2 cost guides and Ontario public EV tariff schedules). Every economic calculation returns the exact assumption dictionary used, and callers can override any cost or tariff parameter directly via MCP tool arguments.
