package com.scholarspace.search.admin;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.List;
import java.util.Map;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/**
 * Automatic subject mapping. The nightly job stores guesses for files no subject owns yet
 * (site/tools/suggest_subjects.py); /admin/subjects.html shows them and one click confirms a guess. The nightly job
 * then reads the confirmed choices from /admin/api/subject-map.tsv into site/tools/subject-map.tsv, and the file
 * appears on the site. Every request needs the X-Admin-Token header; with no ADMIN_TOKEN set, admin is off.
 */
@RestController
public class AdminController {
    private final JdbcTemplate jdbc;
    private final String token;

    public AdminController(JdbcTemplate jdbc, @Value("${admin.token:}") String token) {
        this.jdbc = jdbc;
        this.token = token;
    }

    void check(String given) {
        if (token == null || token.isBlank() || given == null
                || !MessageDigest.isEqual(token.getBytes(StandardCharsets.UTF_8), given.getBytes(StandardCharsets.UTF_8))) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Wrong or missing admin token");
        }
    }

    public record Mapping(String fileId, String subjectId) {
    }

    @GetMapping("/admin/api/suggestions")
    public List<Map<String, Object>> suggestions(@RequestHeader(value = "X-Admin-Token", required = false) String t) {
        check(t);
        return jdbc.queryForList("SELECT s.file_id AS \"fileId\", s.path, s.suggestions::text AS suggestions, "
                + "m.subject_id AS \"confirmed\" FROM subject_suggestions s "
                + "LEFT JOIN subject_mapping m ON m.file_id = s.file_id ORDER BY m.subject_id NULLS FIRST, s.path");
    }

    @GetMapping("/admin/api/subjects")
    public List<Map<String, Object>> subjects(@RequestHeader(value = "X-Admin-Token", required = false) String t) {
        check(t);
        return jdbc.queryForList("SELECT DISTINCT subject_id AS id, subject AS name FROM files ORDER BY name");
    }

    @PostMapping("/admin/api/mapping")
    public Map<String, Object> confirm(@RequestHeader(value = "X-Admin-Token", required = false) String t,
                                       @RequestBody Mapping m) {
        check(t);
        if (m.fileId() == null || !m.fileId().matches("[A-Za-z0-9_-]{10,80}")
                || m.subjectId() == null || !m.subjectId().matches("[a-z0-9-]{2,60}")) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Bad file or subject id");
        }
        jdbc.update("INSERT INTO subject_mapping(file_id, subject_id) VALUES (?, ?) ON CONFLICT (file_id) "
                + "DO UPDATE SET subject_id = EXCLUDED.subject_id, confirmed_at = now()", m.fileId(), m.subjectId());
        return Map.of("ok", true);
    }

    @DeleteMapping("/admin/api/mapping/{fileId}")
    public Map<String, Object> undo(@RequestHeader(value = "X-Admin-Token", required = false) String t,
                                    @PathVariable String fileId) {
        check(t);
        jdbc.update("DELETE FROM subject_mapping WHERE file_id = ?", fileId);
        return Map.of("ok", true);
    }

    /** Confirmed choices for site/tools/subject-map.tsv (read by build_catalog.py). */
    @GetMapping(value = "/admin/api/subject-map.tsv", produces = MediaType.TEXT_PLAIN_VALUE)
    public ResponseEntity<String> subjectMap(@RequestHeader(value = "X-Admin-Token", required = false) String t) {
        check(t);
        StringBuilder sb = new StringBuilder("file_id\tsubject_id\n");
        jdbc.query("SELECT file_id, subject_id FROM subject_mapping ORDER BY file_id",
                rs -> {
                    sb.append(rs.getString(1)).append('\t').append(rs.getString(2)).append('\n');
                });
        return ResponseEntity.ok(sb.toString());
    }
}
