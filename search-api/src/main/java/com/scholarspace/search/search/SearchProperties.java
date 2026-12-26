package com.scholarspace.search.search;

import java.util.List;
import org.springframework.boot.context.properties.ConfigurationProperties;

/** Ranking settings; same meaning as the constants in site/api/search.py. */
@ConfigurationProperties("search")
public record SearchProperties(int maxResults, int candidates, int rrfK, double vectorWeight, double minCosine,
                               List<String> allowedOrigins) {
    public SearchProperties {
        if (maxResults <= 0) maxResults = 6;
        if (candidates <= 0) candidates = 300;
        if (rrfK <= 0) rrfK = 60;
        if (minCosine <= 0) minCosine = 0.25;
        if (allowedOrigins == null) allowedOrigins = List.of();
    }
}
