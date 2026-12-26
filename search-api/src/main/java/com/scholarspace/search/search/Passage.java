package com.scholarspace.search.search;

/** One passage with its file's details, as stored in Postgres. */
public record Passage(int id, String fileId, int page, String text, String subjectId, String subject, String course,
                      String title, String kind, boolean ocr, double quality) {
}
