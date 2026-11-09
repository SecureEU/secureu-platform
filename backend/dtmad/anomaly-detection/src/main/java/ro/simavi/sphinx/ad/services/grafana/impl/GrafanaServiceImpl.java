package ro.simavi.sphinx.ad.services.grafana.impl;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.*;
import org.springframework.stereotype.Service;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestTemplate;
import ro.simavi.sphinx.ad.services.grafana.GrafanaService;
import ro.simavi.sphinx.ad.ws.UpstreamUnavailableException;
import ro.simavi.sphinx.model.grafana.GrafanaDatasource;
import ro.simavi.sphinx.model.grafana.GrafanaDatasourceList;

import java.util.Collections;
import java.util.List;

@Service
public class GrafanaServiceImpl implements GrafanaService {

    private static final Logger logger = LoggerFactory.getLogger(GrafanaServiceImpl.class);

    private final RestTemplate restTemplate;

    /** Grafana is an optional external component; its address and credentials are deployment data. */
    @Value("${ad.grafana.url:http://localhost:3000}")
    private String grafanaUrl;

    @Value("${ad.grafana.username:}")
    private String grafanaUsername;

    @Value("${ad.grafana.password:}")
    private String grafanaPassword;

    @Autowired
    public GrafanaServiceImpl(RestTemplate restTemplate) {
        this.restTemplate = restTemplate;
    }

    @Override
    public List<GrafanaDatasource> getDataSources() {
        HttpEntity<String> entity = new HttpEntity<>(headers());

        ParameterizedTypeReference<GrafanaDatasourceList> parameterizedTypeReference = new ParameterizedTypeReference<GrafanaDatasourceList>(){};

        HttpEntity<GrafanaDatasourceList> response = exchange(HttpMethod.GET, entity, parameterizedTypeReference);

        GrafanaDatasourceList body = response.getBody();
        return body==null ? Collections.emptyList() : body.getDatasourceList();
    }

    @Override
    public String getDataSourcesString() {
        HttpEntity<String> entity = new HttpEntity<>(headers());

        try {
            HttpEntity<String> response = restTemplate.exchange(datasourcesUrl(), HttpMethod.GET, entity, String.class);
            return response.getBody();
        } catch (RestClientException e) {
            throw grafanaUnavailable(e);
        }
    }

    @Override
    public String importDataSource(GrafanaDatasource[] grafanaDatasourceList) {
        String result = "";
        for(GrafanaDatasource grafanaDatasource: grafanaDatasourceList){
            result = result + "<br/>"+importDataSource(grafanaDatasource);
        }
        return result;
    }

    private String importDataSource(GrafanaDatasource grafanaDatasource){
        String result = grafanaDatasource.getName()+" ("+ grafanaDatasource.getId() +"):";

        HttpEntity<GrafanaDatasource> entity = new HttpEntity<>(grafanaDatasource, headers());

        ParameterizedTypeReference<String> parameterizedTypeReference = new ParameterizedTypeReference<String>(){};

        HttpEntity<String> response = null;
        try {
            response = restTemplate.exchange(datasourcesUrl(), HttpMethod.POST, entity, parameterizedTypeReference);
        }catch (Exception e){
            logger.warn("grafana datasource import failed for {}: {}", grafanaDatasource.getName(), e.toString());
            return result + "not imported";
        }
        return result + ((ResponseEntity<String>) response).getStatusCode().toString();
    }

    private <T> HttpEntity<T> exchange(HttpMethod method, HttpEntity<?> entity,
                                       ParameterizedTypeReference<T> type) {
        try {
            return restTemplate.exchange(datasourcesUrl(), method, entity, type);
        } catch (RestClientException e) {
            throw grafanaUnavailable(e);
        }
    }

    private UpstreamUnavailableException grafanaUnavailable(RestClientException e) {
        logger.warn("grafana at {} is not reachable: {}", grafanaUrl, e.toString());
        return new UpstreamUnavailableException("grafana is not reachable");
    }

    private String datasourcesUrl() {
        return grafanaUrl + "/api/datasources";
    }

    private HttpHeaders headers() {
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        headers.setAccept(Collections.singletonList(MediaType.APPLICATION_JSON));
        if (!grafanaUsername.isEmpty() || !grafanaPassword.isEmpty()) {
            headers.setBasicAuth(grafanaUsername, grafanaPassword);
        }
        return headers;
    }
}
