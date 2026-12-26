package com.scholarspace.search.search;

/** A passage id with a ranking score (full-text rank or cosine similarity). */
public record Scored(int id, double score) {
}
