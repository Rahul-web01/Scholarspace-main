package com.scholarspace.search.search;

import com.fasterxml.jackson.annotation.JsonIgnore;
import java.util.List;

/** The same JSON as site/api/search.py, so the site can use either API. */
public record SearchResponse(List<String> terms, List<KeyPoint> keyPoints, List<Result> results, Answer answer,
                             @JsonIgnore List<String> texts) {

    public SearchResponse(List<String> terms, List<KeyPoint> keyPoints, List<Result> results, Answer answer) {
        this(terms, keyPoints, results, answer, List.of());
    }

    public record KeyPoint(String text, int n) {
    }

    public record Result(int n, String title, String subject, String subjectId, String course, int page, String url,
                         boolean scanned, String fileId, String snippet) {
    }

    public record Answer(String text, String by) {
    }

    public SearchResponse withAnswer(Answer a) {
        return new SearchResponse(terms, keyPoints, results, a, texts);
    }
}
