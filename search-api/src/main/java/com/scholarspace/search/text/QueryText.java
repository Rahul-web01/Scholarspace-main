package com.scholarspace.search.text;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Question parsing and sentence picking, ported line for line from site/api/search.py. */
public final class QueryText {
    public static final int SNIPPET = 480;

    private static final Set<String> STOP = Set.of(("a an the is are was were be been being of in on at to for and or not "
            + "no what which who whom how why when where explain define definition describe discuss write short note notes "
            + "about with by from as it its this that these those give list difference differentiate between do does did "
            + "can could should would will shall i me my we you your please tell detail details brief briefly mean meaning "
            + "example examples also more than then there their them they he she his her us our any all some into over "
            + "under using use used").split(" "));
    private static final String[] SUFFIXES = {"ization", "ations", "ation", "ments", "ment", "ness", "ities", "ity",
            "ings", "ing", "ies", "ed", "es", "s"};
    private static final Pattern WORD = Pattern.compile("[a-z0-9]+");
    private static final Pattern SPLIT = Pattern.compile("(?<=[.!?])\\s+(?=[A-Z0-9•\\-(])|\\s*•\\s*|\\n+");
    private static final Pattern DEFINITION = Pattern.compile("\\b(is|are|refers to|means|defined as|known as)\\b");
    private static final Pattern LONG_WORD = Pattern.compile("[A-Za-z]{3,}");
    private static final Pattern PAPERS = Pattern.compile("\\b(question|paper|pyq|exam|important)\\b");

    private QueryText() {
    }

    public static String stem(String word) {
        for (String suf : SUFFIXES) {
            if (word.endsWith(suf) && word.length() - suf.length() >= 3) {
                return word.substring(0, word.length() - suf.length());
            }
        }
        return word;
    }

    /** Distinct lowercase words of the question without stopwords or single letters, at most 16. */
    public static List<String> terms(String text) {
        Set<String> out = new LinkedHashSet<>();
        Matcher m = WORD.matcher(text.toLowerCase(Locale.ROOT));
        while (m.find()) {
            String t = m.group();
            if (!STOP.contains(t) && t.length() > 1) {
                out.add(t);
            }
        }
        return new ArrayList<>(out).subList(0, Math.min(16, out.size()));
    }

    public static boolean wantsPapers(String query) {
        return PAPERS.matcher(query.toLowerCase(Locale.ROOT)).find();
    }

    public static List<String> sentences(String text) {
        List<String> out = new ArrayList<>();
        for (String s : SPLIT.split(text)) {
            if (!s.isBlank()) {
                out.add(s.strip());
            }
        }
        return out;
    }

    public static double sentenceScore(String sent, List<String> stems) {
        String low = sent.toLowerCase(Locale.ROOT);
        Set<String> words = new LinkedHashSet<>();
        Matcher m = WORD.matcher(low);
        while (m.find()) {
            words.add(m.group());
        }
        double hits = 0;
        for (String s : stems) {
            if (words.stream().anyMatch(w -> w.startsWith(s))) {
                hits++;
            }
        }
        if (hits > 0 && DEFINITION.matcher(low).find()) {
            hits += 0.5; // definitions make good answers
        }
        if (sent.length() < 30 || sent.length() > 400) {
            hits *= 0.6;
        }
        return hits;
    }

    /** A key point should be prose, not a table row, code or a list of numbers. */
    public static boolean readable(String sent) {
        if (sent.isEmpty()) {
            return false;
        }
        long letters = sent.chars().filter(Character::isLetter).count();
        long words = LONG_WORD.matcher(sent).results().count();
        return (double) letters / sent.length() >= 0.7 && words >= 6;
    }

    /** The best sentence plus its neighbours, up to SNIPPET characters. */
    public record Snippet(String text, int lo, int hi) {
    }

    public static Snippet snippetAround(List<String> sents, int best) {
        if (sents.isEmpty()) {
            return new Snippet("", 0, 0);
        }
        int lo = best, hi = best;
        String snippet = sents.get(best);
        while (snippet.length() < SNIPPET) {
            boolean grew = false;
            if (hi < sents.size() - 1) {
                hi++;
                grew = true;
            }
            if (lo > 0 && String.join(" ", sents.subList(lo - 1, hi + 1)).length() <= SNIPPET) {
                lo--;
                grew = true;
            }
            snippet = String.join(" ", sents.subList(lo, hi + 1));
            if (!grew) {
                break;
            }
        }
        if (snippet.length() > SNIPPET + 120) {
            String cut = snippet.substring(0, SNIPPET + 120);
            int space = cut.lastIndexOf(' ');
            snippet = (space > 0 ? cut.substring(0, space) : cut) + " …";
        }
        return new Snippet(snippet, lo, hi);
    }
}
