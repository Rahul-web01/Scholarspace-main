package com.scholarspace.search.search;

import com.scholarspace.search.embed.QueryEncoder;
import com.scholarspace.search.text.QueryText;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import org.springframework.stereotype.Service;

/**
 * Hybrid search, the same steps as site/api/search.py: full-text and vector rankings merged with reciprocal rank
 * fusion, syllabus/papers/noisy OCR weighted lower, at most two passages per file, then key points picked from the
 * best sentences.
 */
@Service
public class SearchService {
    public enum Mode { HYBRID, FULLTEXT, VECTOR }

    private final PassageRepository repo;
    private final QueryEncoder embedder;
    private final SearchProperties props;

    public SearchService(PassageRepository repo, QueryEncoder embedder, SearchProperties props) {
        this.repo = repo;
        this.embedder = embedder;
        this.props = props;
    }

    /** Reciprocal rank fusion: sum over rankings of weight / (k + rank). */
    public static Map<Integer, Double> fuse(List<List<Scored>> rankings, List<Double> weights, int k) {
        Map<Integer, Double> fused = new LinkedHashMap<>();
        for (int r = 0; r < rankings.size(); r++) {
            double w = weights.get(r);
            List<Scored> ranking = rankings.get(r);
            for (int i = 0; i < ranking.size(); i++) {
                fused.merge(ranking.get(i).id(), w / (k + i + 1), Double::sum);
            }
        }
        return fused;
    }

    static double weight(Passage p, boolean wantsPapers) {
        double kind = switch (p.kind()) {
            case "syllabus" -> 0.45;
            case "papers" -> wantsPapers ? 1.0 : 0.8;
            default -> 1.0;
        };
        return kind * (0.6 + 0.4 * p.quality());
    }

    public SearchResponse search(String query, String subject, Mode mode) {
        List<String> terms = QueryText.terms(query);
        List<String> stems = terms.stream().map(QueryText::stem).toList();
        if (terms.isEmpty()) {
            return new SearchResponse(List.of(), List.of(), List.of(), null);
        }
        List<List<Scored>> rankings = new ArrayList<>();
        List<Double> weights = new ArrayList<>();
        if (mode != Mode.VECTOR) {
            rankings.add(repo.fullText(terms, props.candidates()));
            weights.add(1.0);
        }
        double vw = mode == Mode.VECTOR ? 1.0 : props.vectorWeight();
        if (mode != Mode.FULLTEXT && vw > 0) {
            float[] vec = embedder.embed(query);
            if (vec != null) {
                rankings.add(repo.nearest(vec, props.candidates(), props.minCosine()));
                weights.add(vw);
            }
        }
        Map<Integer, Double> fused = fuse(rankings, weights, props.rrfK());
        if (fused.isEmpty()) {
            return new SearchResponse(stems, List.of(), List.of(), null);
        }
        Map<Integer, Passage> meta = repo.passages(fused.keySet());
        boolean wantsPapers = QueryText.wantsPapers(query);
        List<Passage> ranked = fused.entrySet().stream()
                .filter(e -> meta.containsKey(e.getKey()))
                .filter(e -> subject == null || subject.equals(meta.get(e.getKey()).subjectId()))
                .sorted(Comparator.comparingDouble(e -> -e.getValue() * weight(meta.get(e.getKey()), wantsPapers)))
                .map(e -> meta.get(e.getKey())).toList();
        return build(stems, ranked);
    }

    private record Point(boolean ocr, double score, int n, String text) {
    }

    SearchResponse build(List<String> stems, List<Passage> ranked) {
        List<SearchResponse.Result> results = new ArrayList<>();
        List<String> texts = new ArrayList<>();
        Map<String, Integer> perFile = new HashMap<>();
        List<Point> points = new ArrayList<>();
        int need = Math.max(1, (int) Math.ceil(stems.size() * 0.6));
        for (Passage p : ranked) {
            if (perFile.getOrDefault(p.fileId(), 0) >= 2) {
                continue;
            }
            perFile.merge(p.fileId(), 1, Integer::sum);
            int n = results.size() + 1;
            List<String> sents = QueryText.sentences(p.text());
            double[] scores = sents.stream().mapToDouble(s -> QueryText.sentenceScore(s, stems)).toArray();
            int best = 0;
            for (int i = 1; i < scores.length; i++) {
                if (scores[i] > scores[best]) {
                    best = i;
                }
            }
            QueryText.Snippet sn = QueryText.snippetAround(sents, best);
            String snippet = (sn.lo() > 0 ? "… " : "") + sn.text() + (sn.hi() < sents.size() - 1 ? " …" : "");
            results.add(new SearchResponse.Result(n, p.title(), p.subject(), p.subjectId(), p.course(), p.page(),
                    "https://drive.google.com/file/d/" + p.fileId() + "/view", p.ocr(), p.fileId(), snippet));
            texts.add(p.text());
            for (int i = 0; i < sents.size(); i++) {
                String s = sents.get(i);
                if (!"syllabus".equals(p.kind()) && scores[i] >= Math.max(1, need - 0.5) && s.length() >= 30
                        && s.length() <= 400 && QueryText.readable(s)) {
                    points.add(new Point(p.ocr(), scores[i], n, s));
                }
            }
            if (results.size() >= props.maxResults()) {
                break;
            }
        }
        return new SearchResponse(stems, keyPoints(stems, results, points), results, null, texts);
    }

    /** Key points must contain the question's most specific word (the one found in the fewest snippets). */
    static List<SearchResponse.KeyPoint> keyPoints(List<String> stems, List<SearchResponse.Result> results,
                                                   List<Point> points) {
        List<String> texts = results.stream()
                .map(r -> String.join(" ", QueryText.sentences(r.snippet())).toLowerCase(Locale.ROOT)).toList();
        String specific = null;
        long fewest = Long.MAX_VALUE;
        for (String st : stems) {
            long found = texts.stream().filter(t -> t.contains(st)).count();
            if (found > 0 && found < fewest) {
                fewest = found;
                specific = st;
            }
        }
        List<Point> sorted = new ArrayList<>(points);
        // typed text first (OCR only fills gaps), then higher score, then earlier passage, then text
        sorted.sort(Comparator.comparing(Point::ocr).thenComparing(p -> -p.score()).thenComparingInt(Point::n)
                .thenComparing(Point::text));
        List<SearchResponse.KeyPoint> out = new ArrayList<>();
        Set<String> seen = new HashSet<>();
        for (Point p : sorted.subList(0, Math.min(30, sorted.size()))) {
            if (specific != null && stems.size() > 1 && !p.text().toLowerCase(Locale.ROOT).contains(specific)) {
                continue;
            }
            String sig = p.text().toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9]", "");
            sig = sig.substring(0, Math.min(80, sig.length()));
            if (!seen.add(sig)) {
                continue;
            }
            out.add(new SearchResponse.KeyPoint(p.text(), p.n()));
            if (out.size() >= 4) {
                break;
            }
        }
        return out;
    }

    public long passageCount() {
        return repo.count();
    }

}
