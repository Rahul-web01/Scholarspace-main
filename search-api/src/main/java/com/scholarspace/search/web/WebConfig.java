package com.scholarspace.search.web;

import com.scholarspace.search.search.SearchProperties;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.CorsRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

/** The static site (another domain) calls /api/search from the browser. */
@Configuration
public class WebConfig implements WebMvcConfigurer {
    private final SearchProperties props;

    public WebConfig(SearchProperties props) {
        this.props = props;
    }

    @Override
    public void addCorsMappings(CorsRegistry registry) {
        registry.addMapping("/api/**").allowedOrigins(props.allowedOrigins().toArray(String[]::new))
                .allowedMethods("GET");
    }
}
