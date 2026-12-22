# People log

When and where people are about, for telling the usual from the unusual later: somebody by the printer on a Saturday afternoon is news only where nobody is as a rule. It takes weeks to know what is usual, so the record can start before anything reads it. Nothing reads it yet.

It is off by default. To keep it:

```toml
[server]
people_log = true
```

- **What is kept**: for each quarter of an hour, how many seconds the robot looked from each square metre of the map, and in how many of them somebody was seen in each square, with the most at once. The looking is kept too: *nobody seen* and *nobody looked* are not the same.
- **What is not**: no pictures, nothing about who, no way anybody took.
- **When**: only while the robot's own person detector looks anyway. Nothing is switched on for it, and while its sensors rest on the dock nothing is counted.
- **How sure**: the detector is taken at its word, so a coat on a stand may count. The numbers compare one time with another; they do not count heads. People further than 8 m are left out: the detector's distance is too coarse there.
- **Where**: `data/people/<year>-<month>.jsonl`, kept for a year. One line a quarter of an hour: `at` (Unix time it starts), `map`, `looked` (`{"x,y": seconds}`, the square's lower corner in metres), `seen` (`{"x,y": [seconds, most at once]}`). A restart makes two lines of a quarter; add them up.

People who work there should know it is kept.

Code: `amr_cockpit/people_log.py`.
