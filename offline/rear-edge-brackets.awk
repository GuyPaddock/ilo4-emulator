# Run on the six-channel passive CSV. Each edge is bracketed by two reads
# of the same fan. Pair edges by ordinal only when their endpoints agree.
BEGIN { FS = "," }
NR == 1 { next }
{
    for (fan = 1; fan <= 6; fan++) {
        time_s = $(2 * fan - 1) + 0
        duty = $(2 * fan) + 0
        if (NR > 2 && duty != last_duty[fan]) {
            edge = ++edges[fan]
            start[fan,edge] = last_time[fan]
            end_time[fan,edge] = time_s
            before[fan,edge] = last_duty[fan]
            after[fan,edge] = duty
        }
        last_duty[fan] = duty
        last_time[fan] = time_s
    }
}
END {
    for (fan = 1; fan <= 6; fan++)
        printf "fan %d: %d changes\n", fan, edges[fan]
    if (edges[4] != edges[5] || edges[4] != edges[6]) exit 1
    print "rear edge,from,to,latest prior read (s),earliest changed read (s),overlap (s)"
    for (edge = 1; edge <= edges[4]; edge++) {
        low = start[4,edge]
        high = end_time[4,edge]
        for (fan = 5; fan <= 6; fan++) {
            if (before[fan,edge] != before[4,edge] || after[fan,edge] != after[4,edge]) exit 1
            if (start[fan,edge] > low) low = start[fan,edge]
            if (end_time[fan,edge] < high) high = end_time[fan,edge]
        }
        printf "%d,%d,%d,%.3f,%.3f,%.3f\n", edge, before[4,edge], after[4,edge], low, high, high-low
        if (high <= low) exit 1
        if (after[4,edge] < before[4,edge]) {
            drop_low = low
            drop_high = high
        } else if (drop_high) {
            printf "  common-edge low interval: %.3f to %.3f s\n", low-drop_high, high-drop_low
            drop_high = 0
        }
    }
}
