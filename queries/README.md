# Example SPARQL queries

Run any of these with `python -m scms kg-query queries/<file>.rq`. Prefixes (scms, sosa, schema, skos, rdfs, prov) are added automatically.

| File | Question |
|---|---|
| `instruments_pm25_homes.rq` | Which instruments and data sources measured PM2.5 in homes, in how many papers? |
| `species_counts.rq` | How many papers measured each species, with its ontology class? |
| `particulate_rollup.rq` | Papers measuring anything under ENVO "aerosol" (PM2.5, PM10, UFP, PM1...), via the class hierarchy |
| `evidence_for.rq` | The evidence quotes behind every "Ozone (O3)" assertion |
| `instruments_by_country.rq` | Instrument roles (sensor, sampler, platform, procedure) by study country |
