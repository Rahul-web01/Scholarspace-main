package com.scholarspace.search.embed;

/** Turns a question into a unit-length vector comparable with the passages' embeddings. */
public interface QueryEncoder {
    /** The question's vector, or null if the encoder cannot run (search then uses full-text only). */
    float[] embed(String query);
}
