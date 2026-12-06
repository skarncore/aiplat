# A/B handoff: full context vs context pack

Задач: 3, прогонов: 6

## Качество

| Плечо | Acceptance | Прогонов |
|---|---:|---:|
| baseline | 3/3 | 3 |
| pack | 3/3 | 3 |

## Объём (главные метрики)

| Метрика | baseline | pack | Δ |
|---|---:|---:|---:|
| cache_read | 790912 | 88448 | -88.8% |
| prompt_total | 873317 | 110577 | -87.3% |
| input (fresh) | 82405 | 22129 | -73.1% |
| cache_write | 0 | 0 | n/a |
| cache_read / сообщение | 19290.5 | 5528.0 | -71.3% |
| output | 5713 | 2719 | -52.4% |
| reasoning | 2888 | 879 | -69.6% |
| output + reasoning | 8601 | 3598 | -58.2% |
| total (prompt+out+reason) | 881918 | 114175 | -87.1% |
| pack_tokens | 0 | 541 | n/a |
| секунды | 128.9 | 47.8 | -62.9% |

## Гейты

- quality_gate (acceptance B≥A и 100%): **PASS**
- volume_gate (cache_read B≤A и prompt_total B<A): **PASS**
- итог: **включать можно**

## По задачам: все типы токенов (baseline → pack)

| Задача | acc b/p | input | cache_read | cache_write | output | reasoning | prompt_total | total |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| task02 | 1/1 | 13825 → 7952 | 86272 → 35712 | 0 → 0 | 1942 → 1220 | 857 → 409 | 100097 → 43664 | 102896 → 45293 |
| task05 | 1/1 | 15240 → 7483 | 173824 → 27136 | 0 → 0 | 2118 → 796 | 1395 → 267 | 189064 → 34619 | 192577 → 35682 |
| task07 | 1/1 | 53340 → 6694 | 530816 → 25600 | 0 → 0 | 1653 → 703 | 636 → 203 | 584156 → 32294 | 586445 → 33200 |
