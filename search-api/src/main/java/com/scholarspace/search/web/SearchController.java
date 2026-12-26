package com.scholarspace.search.web;

import com.scholarspace.search.answer.AnswerService;
import com.scholarspace.search.search.SearchResponse;
import com.scholarspace.search.search.SearchService;
import java.time.Duration;
import java.util.Map;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** GET /api/search: the same contract as site/api/search.py. */
@RestController
public class SearchController {
    private static final Logger log = LoggerFactory.getLogger(SearchController.class);
    private static final int MAX_QUERY = 300;

    private final SearchService search;
    private final AnswerService answers;

    public SearchController(SearchService search, AnswerService answers) {
        this.search = search;
        this.answers = answers;
    }

    @GetMapping("/api/search")
    public ResponseEntity<?> search(@RequestParam(defaultValue = "") String q,
                                    @RequestParam(required = false) String subject,
                                    @RequestParam(defaultValue = "") String answer,
                                    @RequestParam(defaultValue = "hybrid") String mode) {
        String query = q.replaceAll("\\s+", " ").strip();
        if (query.length() > MAX_QUERY) {
            query = query.substring(0, MAX_QUERY);
        }
        if (subject != null && !subject.matches("[a-z0-9-]{2,60}")) {
            subject = null;
        }
        if (query.length() < 2) {
            return ResponseEntity.badRequest().body(Map.of("error", "Please type a question or topic."));
        }
        SearchService.Mode m = switch (mode) {
            case "bm25", "fulltext" -> SearchService.Mode.FULLTEXT;
            case "vector" -> SearchService.Mode.VECTOR;
            default -> SearchService.Mode.HYBRID;
        };
        long started = System.currentTimeMillis();
        SearchResponse res = search.search(query, subject, m);
        if ("1".equals(answer)) {
            res = res.withAnswer(answers.answer(query, res));
        }
        // one line per search: what students look for and what finds nothing
        log.info("search q=\"{}\" subject={} results={} answered={} ms={}", query.replace("\"", "'"), subject,
                res.results().size(), res.answer() != null, System.currentTimeMillis() - started);
        // an answer that failed (rate limit, timeout) must not be cached: the next request retries
        boolean failedAnswer = "1".equals(answer) && !res.results().isEmpty() && res.answer() == null;
        return ResponseEntity.ok().cacheControl(failedAnswer ? CacheControl.noStore()
                : CacheControl.maxAge(Duration.ofMinutes(5)).cachePublic()).body(res);
    }

    @GetMapping("/api/health")
    public Map<String, Object> health() {
        return Map.of("ok", true, "passages", search.passageCount());
    }

    @ExceptionHandler(Exception.class)
    public ResponseEntity<Map<String, String>> failed(Exception e) {
        log.error("search failed", e); // never show internals to visitors
        return ResponseEntity.internalServerError().body(Map.of("error", "Search isn't working right now. Please try again."));
    }
}
