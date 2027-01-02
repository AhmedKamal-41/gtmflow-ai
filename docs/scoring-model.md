# Target-customer ranking

The active seller profile defines which customers to look for. Ranking requires at least one configured criterion. The same lead can have a different priority for a different seller or revision. The score measures fit to those preferences. It does not establish interest, timing or purchase intent.

| Criterion | Default weight | Evidence |
|---|---:|---|
| Industry | 35 | Recorded industry |
| Company size | 25 | Employee range |
| Location | 20 | Lead location and supported location fields |
| Contact role | 15 | Job title |
| Keywords | 5 | Supported notes and description fields |

Only configured criteria contribute to the denominator. A full match earns its weight, a partial match earns half and a mismatch or unknown value earns zero. Divide earned points by configured weight, multiply by 100 and round half up. Evidence coverage divides the known weight, including observed mismatches, by configured weight.

| Condition | Display |
|---|---|
| Coverage below 50% | Needs data, regardless of score |
| Adequate coverage and score 75–100 | Hot |
| Adequate coverage and score 45–74 | Warm |
| Adequate coverage and score 0–44 | Cold |
| No current ranking | Needs ranking or setup |

For example, with industry and company size enabled, an industry match and unknown size yield 35 of 60 points, a score of 58 and 58.3% coverage. The lead is Warm. The missing size is useful information to collect.

The inbox shows the strongest matching criterion and relevant missing fields where available. Scores keep the targeting hash, scorer and normalization versions and the inputs used. A changed target or edited record can make an older result stale. Historical scores never authorize delivery. Contact holds and incomplete imports remain independent gates.

See [the scorer](../backend/app/scoring/fit.py), [current ranking queries](../backend/app/services/fit_queries.py) and [profile ranking tests](../backend/tests/test_profile_ranking.py).
