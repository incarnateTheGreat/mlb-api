# Sabermetrics and Baseball Statistics

## WAR: wins above replacement

Wins Above Replacement (WAR) estimates a player's value in wins relative to a replacement-level player, not an average player. Position-player WAR incorporates batting, baserunning, fielding, and positional and league adjustments. WAR is an estimate, not a literal count of games a player personally won. Identify the provider before comparing values.

## WAR provider variants: fWAR and bWAR

fWAR identifies FanGraphs' wins above replacement; bWAR or rWAR identifies Baseball-Reference's version. Pitching WAR differs by provider: FanGraphs uses FIP in its pitching calculation, while Baseball-Reference uses runs allowed per nine innings with adjustments. The providers estimate value above replacement but use different methods, so their WAR values are not interchangeable. Compare like providers and distinguish pitching from position-player WAR.

## OPS: on-base plus slugging

On-base Plus Slugging (OPS) is OBP + SLG: on-base percentage plus slugging percentage. It combines reaching base with hitting for extra bases. Worked example: an OBP of .350 and SLG of .450 produce an OPS of .800. This is illustrative, not a player's reported performance. OPS is not itself adjusted for park or era, so a fixed label such as '.800 is always above average' is not reliable across contexts.

## OBP: on-base percentage

On-base percentage (OBP) measures how often a batter reaches base through hits, walks, or hit-by-pitches. Unlike batting average, OBP includes walks and hit-by-pitches as successful times on base. Reaching on an error, a fielder's choice, or a dropped third strike does not count as a successful time on base for OBP. Sacrifice bunts are excluded from its calculation. OBP is not simply the proportion of all trips to the plate on which the batter physically reaches a base.

## SLG: slugging percentage

Slugging percentage (SLG) is total bases from hits divided by at-bats. A single counts as one total base, a double as two, a triple as three, and a home run as four. The formula is SLG = (1B + 2 x 2B + 3 x 3B + 4 x HR) / AB, where 1B, 2B, and 3B are counts of singles, doubles, and triples. Walks and hit-by-pitches do not count in the slugging calculation. Despite its name, slugging is an average number of hit bases per at-bat, not the percentage of at-bats that produce a hit; that latter rate is batting average.

## SLG worked example: total bases, not hits

Illustrative example, not a real player's statistics: in 10 at-bats, a hitter records two singles, one double, and one home run. Those four hits produce 2 + 2 + 4 = 8 total bases. SLG is 8 / 10 = .800, while batting average is 4 / 10 = .400. Any walks are outside those 10 at-bats and add no total bases for SLG. A double's two-base weight does not mean it is worth exactly twice a single in runs scored; SLG weights bases, not run value.

## FIP: fielding independent pitching

Fielding Independent Pitching (FIP) focuses on strikeouts, walks, hit-by-pitches, and home runs, rather than results on balls put into the field of play. Strikeouts are not the same as individual strikes thrown. FIP is expressed on an ERA-like scale and uses innings pitched and a scaling constant. Lower FIP generally indicates better performance in these components. FIP is not a guarantee of future ERA and does not measure every aspect of pitching or defense; compare it with ERA and the sample size rather than treating either as infallible.

## wOBA: weighted on-base average

Weighted on-base average (wOBA) measures batting production by weighting outcomes according to their average contribution to scoring runs. It credits unintentional walks, hit-by-pitches, singles, doubles, triples, and home runs, with different weights rather than treating every time on base equally. Unlike SLG's base counts, these are run-value weights: a double is not automatically worth twice a single. wOBA describes production at the plate, not a player's fielding or a guarantee about the next plate appearance.

## wOBA calculation: season-specific weights

To calculate wOBA, multiply each count of unintentional walks, hit-by-pitches, singles, doubles, triples, and home runs by its season-specific weight, then sum those products. Divide by AB + unintentional BB + SF + HBP: at-bats, unintentional walks, sacrifice flies, and hit-by-pitches. Intentional walks are excluded from both numerator and denominator. The coefficients depend on the season's run environment; do not reuse one year's weights as universal constants. This corpus supplies no current-season coefficients, so it cannot support an exact player wOBA calculation by itself.

## wRC+: weighted runs created plus

Weighted runs created plus (wRC+) expresses batting run creation relative to league average, adjusting for context such as ballpark and era. League average is 100; each point above or below 100 represents one percentage point above or below average on this scale. Illustrative example, not a real player's statistics: 120 means 20 percent above average, while 80 means 20 percent below average. wRC+ is not an RBI total or a measure of fielding, and a high value does not guarantee future performance.

## OPS+: adjusted on-base plus slugging

OPS+ is an index that adjusts on-base plus slugging for league and ballpark context, with 100 representing league average. Above 100 is above average and below 100 is below average on the adjusted scale. OPS and OPS+ are not interchangeable: OPS is OBP + SLG, while OPS+ requires league and park information. An OPS+ value is not a player's raw OPS or an unadjusted percentage comparison between two raw OPS values. OPS+ and wRC+ can give similar assessments of batting but are distinct metrics, not two names for the same calculation.

## BABIP: batting average on balls in play

Batting average on balls in play (BABIP) measures how often balls hit into the field of play become hits, excluding home runs. Strikeouts and home runs are outside the balls-in-play sample. BABIP can describe a hitter's results or the hits a pitcher allows on balls in play; it is not overall batting average. Illustrative example, not a real player's statistics: three hits in twelve balls in play yield a BABIP of 3 / 12 = .250. This example does not count home runs among those hits or balls in play.

## BABIP interpretation: skill and small samples

A high or low BABIP does not prove that a hitter or pitcher was simply lucky or unlucky. Skill can affect BABIP: hitters differ in their ability to make hard contact, and pitchers differ in inducing weak contact. Examine the sample size and the player's longer record before interpreting a short stretch. A small sample is not proof of a lasting change in ability. Do not assume every player must reach the same BABIP, or promise that a particular player's next results will reverse; regression is not a guaranteed outcome for an individual.

## Exit velocity and launch angle

Exit velocity measures the ball's speed immediately after contact, commonly in miles per hour. Launch angle is its vertical departure angle, measured in degrees. These describe contact quality and batted-ball shape, not a guaranteed hit or home run. Average readings can hide different distributions of contact; they should not be treated as certainty about the next plate appearance.
