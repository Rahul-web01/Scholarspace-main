package com.scholarspace.search.embed;

import java.text.Normalizer;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.function.Predicate;

/** BERT-uncased WordPiece tokenizer, identical to site/api/_rag/embed.py (and to the model's tokenizer.json). */
public final class WordPiece {
    public static final String UNK = "[UNK]";
    public static final int MAX_WORD = 100;
    public static final int MAX_TOKENS = 512;

    private WordPiece() {
    }

    static boolean isPunct(int cp) {
        if ((cp >= 33 && cp <= 47) || (cp >= 58 && cp <= 64) || (cp >= 91 && cp <= 96) || (cp >= 123 && cp <= 126)) {
            return true;
        }
        return switch (Character.getType(cp)) {
            case Character.CONNECTOR_PUNCTUATION, Character.DASH_PUNCTUATION, Character.START_PUNCTUATION,
                 Character.END_PUNCTUATION, Character.INITIAL_QUOTE_PUNCTUATION, Character.FINAL_QUOTE_PUNCTUATION,
                 Character.OTHER_PUNCTUATION -> true;
            default -> false;
        };
    }

    static boolean isCjk(int cp) {
        return (cp >= 0x4E00 && cp <= 0x9FFF) || (cp >= 0x3400 && cp <= 0x4DBF) || (cp >= 0x20000 && cp <= 0x2A6DF)
                || (cp >= 0x2A700 && cp <= 0x2B73F) || (cp >= 0x2B740 && cp <= 0x2B81F) || (cp >= 0x2B820 && cp <= 0x2CEAF)
                || (cp >= 0xF900 && cp <= 0xFAFF) || (cp >= 0x2F800 && cp <= 0x2FA1F);
    }

    /** Clean control characters, space out CJK, lowercase and strip accents. */
    public static String normalize(String text) {
        StringBuilder out = new StringBuilder(text.length());
        text.codePoints().forEach(cp -> {
            if (cp == 0 || cp == 0xFFFD) {
                return;
            }
            int type = Character.getType(cp);
            if (cp == '\t' || cp == '\n' || cp == '\r' || type == Character.SPACE_SEPARATOR) {
                out.append(' ');
            } else if (type == Character.CONTROL || type == Character.FORMAT || type == Character.UNASSIGNED
                    || type == Character.PRIVATE_USE) {
                // dropped, like the original tokenizer (PDF bullet glyphs are private-use characters)
            } else if (isCjk(cp)) {
                out.append(' ').appendCodePoint(cp).append(' ');
            } else {
                out.appendCodePoint(cp);
            }
        });
        String nfd = Normalizer.normalize(out.toString().toLowerCase(Locale.ROOT), Normalizer.Form.NFD);
        StringBuilder clean = new StringBuilder(nfd.length());
        nfd.codePoints().filter(cp -> Character.getType(cp) != Character.NON_SPACING_MARK).forEach(clean::appendCodePoint);
        return clean.toString();
    }

    /** Split on whitespace; every punctuation mark is its own word. */
    public static List<String> words(String text) {
        List<String> out = new ArrayList<>();
        for (String chunk : normalize(text).trim().split("\\s+")) {
            StringBuilder cur = new StringBuilder();
            chunk.codePoints().forEach(cp -> {
                if (isPunct(cp)) {
                    if (!cur.isEmpty()) {
                        out.add(cur.toString());
                        cur.setLength(0);
                    }
                    out.add(new String(Character.toChars(cp)));
                } else {
                    cur.appendCodePoint(cp);
                }
            });
            if (!cur.isEmpty()) {
                out.add(cur.toString());
            }
        }
        return out;
    }

    public static List<String> wordpiece(String word, Predicate<String> inVocab) {
        if (word.codePointCount(0, word.length()) > MAX_WORD) {
            return List.of(UNK);
        }
        List<String> pieces = new ArrayList<>();
        int start = 0;
        while (start < word.length()) {
            int end = word.length();
            String piece = null;
            while (start < end) {
                String sub = start == 0 ? word.substring(start, end) : "##" + word.substring(start, end);
                if (inVocab.test(sub)) {
                    piece = sub;
                    break;
                }
                end = Character.isLowSurrogate(word.charAt(end - 1)) && end - 2 > start ? end - 2 : end - 1;
            }
            if (piece == null) {
                return List.of(UNK);
            }
            pieces.add(piece);
            start = end;
        }
        return pieces;
    }

    public static List<String> tokenize(String text, Predicate<String> inVocab) {
        List<String> out = new ArrayList<>();
        for (String w : words(text)) {
            out.addAll(wordpiece(w, inVocab));
            if (out.size() >= MAX_TOKENS) {
                return out.subList(0, MAX_TOKENS);
            }
        }
        return out;
    }
}
