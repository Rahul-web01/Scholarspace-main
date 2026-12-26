package com.scholarspace.search.search;

import java.util.ArrayList;
import java.util.Collection;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

/** Postgres full-text search (tsvector + ts_rank_cd) and pgvector cosine search over the passages. */
@Repository
public class PassageRepository {
    private final JdbcTemplate jdbc;

    public PassageRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    /** "a | b | c" from already-cleaned terms; only [a-z0-9] reaches the query. */
    static String tsquery(List<String> terms) {
        return terms.stream().map(t -> t.replaceAll("[^a-z0-9]", "")).filter(t -> !t.isEmpty())
                .collect(Collectors.joining(" | "));
    }

    /**
     * BM25 over the tsvectors (k1 = 1.2, b = 0.75), like SQLite FTS5 on the Python side: term frequency from each
     * lexeme's positions, IDF from term_stats (document frequencies written by the nightly sync), length = number
     * of distinct lexemes. Postgres' own ts_rank has no IDF, so common words like "main" would swamp rare ones.
     */
    public List<Scored> fullText(List<String> terms, int limit) {
        String q = tsquery(terms);
        if (q.isEmpty()) {
            return List.of();
        }
        return jdbc.query("""
                WITH stats AS (
                    SELECT coalesce((SELECT value::float FROM sync_state WHERE key = 'n_docs'), 1) AS n,
                           coalesce((SELECT value::float FROM sync_state WHERE key = 'avg_len'), 1) AS avg_len),
                query AS (
                    SELECT t.lexeme, ln(1 + (s.n - t.ndoc + 0.5) / (t.ndoc + 0.5)) AS idf
                    FROM term_stats t, stats s
                    WHERE t.lexeme IN (SELECT lexeme FROM unnest(to_tsvector('english', ?)))),
                candidates AS (
                    -- cheap pre-filter: the passages ts_rank likes best, then exact BM25 on those
                    SELECT id, tsv FROM chunks WHERE tsv @@ to_tsquery('english', ?)
                    ORDER BY ts_rank(tsv, to_tsquery('english', ?), 1) DESC LIMIT 1500)
                SELECT c.id, sum(query.idf * (u.tf * 2.2) / (u.tf + 1.2 * (0.25 + 0.75 * length(c.tsv) / s.avg_len))) AS score
                FROM candidates c
                CROSS JOIN stats s
                CROSS JOIN LATERAL (SELECT lexeme, array_length(positions, 1) AS tf FROM unnest(c.tsv)) u
                JOIN query ON query.lexeme = u.lexeme
                GROUP BY c.id
                ORDER BY score DESC, c.id
                LIMIT ?""",
                (rs, i) -> new Scored(rs.getInt(1), rs.getDouble(2)), String.join(" ", terms), q, q, limit);
    }

    static String vectorLiteral(float[] v) {
        StringBuilder sb = new StringBuilder(v.length * 10).append('[');
        for (int i = 0; i < v.length; i++) {
            if (i > 0) {
                sb.append(',');
            }
            sb.append(v[i]);
        }
        return sb.append(']').toString();
    }

    public List<Scored> nearest(float[] vector, int limit, double minCosine) {
        String lit = vectorLiteral(vector);
        List<Scored> rows = jdbc.query("SELECT id, 1 - (embedding <=> ?::vector) AS sim FROM chunks "
                        + "WHERE embedding IS NOT NULL ORDER BY embedding <=> ?::vector LIMIT ?",
                (rs, i) -> new Scored(rs.getInt(1), rs.getDouble(2)), lit, lit, limit);
        return rows.stream().filter(s -> s.score() >= minCosine).toList();
    }

    public Map<Integer, Passage> passages(Collection<Integer> ids) {
        Map<Integer, Passage> out = new HashMap<>();
        List<Integer> list = new ArrayList<>(ids);
        for (int i = 0; i < list.size(); i += 500) {
            List<Integer> part = list.subList(i, Math.min(list.size(), i + 500));
            String marks = part.stream().map(x -> "?").collect(Collectors.joining(","));
            jdbc.query("SELECT c.id, c.file_id, c.page, c.text, f.subject_id, f.subject, f.course, f.title, f.kind, "
                            + "c.ocr, c.quality FROM chunks c JOIN files f ON f.id = c.file_id WHERE c.id IN (" + marks + ")",
                    rs -> {
                        Passage p = new Passage(rs.getInt(1), rs.getString(2), rs.getInt(3), rs.getString(4),
                                rs.getString(5), rs.getString(6), rs.getString(7), rs.getString(8), rs.getString(9),
                                rs.getBoolean(10), rs.getDouble(11));
                        out.put(p.id(), p);
                    }, part.toArray());
        }
        return out;
    }

    public long count() {
        Long n = jdbc.queryForObject("SELECT count(*) FROM chunks", Long.class);
        return n == null ? 0 : n;
    }
}
