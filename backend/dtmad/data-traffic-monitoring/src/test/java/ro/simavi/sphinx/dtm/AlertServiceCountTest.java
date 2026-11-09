package ro.simavi.sphinx.dtm;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import ro.simavi.sphinx.dtm.entities.AlertEntity;
import ro.simavi.sphinx.dtm.jpa.repositories.DtmAlertRepository;
import ro.simavi.sphinx.dtm.services.impl.AlertServiceImpl;
import ro.simavi.sphinx.model.event.AlertEventModel;
import ro.simavi.sphinx.model.event.AlertMetadataModel;
import ro.simavi.sphinx.model.event.AlertModel;

import java.time.LocalDateTime;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;

/**
 * collect() used to add the incoming alert to alertModelList BEFORE searching that list, so the
 * alert matched itself and the count=1 initialisation never ran; and since persist() writes the
 * incoming model, every repeat was stored with that model's count (0) while the increment went to
 * the list entry. AlertsTab's `count || 1` then hid the zeroes.
 */
class AlertServiceCountTest {

    private DtmAlertRepository repository;
    private AlertServiceImpl service;

    @BeforeEach
    void setUp() {
        repository = mock(DtmAlertRepository.class);
        service = new AlertServiceImpl(repository);
    }

    private AlertEventModel suricataAlert(String signatureSeverity) {
        AlertMetadataModel metadata = new AlertMetadataModel();
        if (signatureSeverity != null) {
            metadata.setSignatureSeverity(new String[]{signatureSeverity});
        }

        AlertModel alert = new AlertModel();
        alert.setSignature("ET SCAN Potential SSH Scan");
        alert.setCategory("Attempted Information Leak");
        alert.setAction("allowed");
        alert.setSeverity("2");
        alert.setMetadata(metadata);

        AlertEventModel model = new AlertEventModel();
        model.setAlert(alert);
        model.setHost("sensor-1");
        model.setSrcIp("10.0.0.5");
        model.setSrcPort("51514");
        model.setDestIp("10.0.0.9");
        model.setDestPort("22");
        model.setProtocol("TCP");
        model.setTimestamp(LocalDateTime.of(2026, 11, 9, 14, 5, 0));
        model.setTimestamp2(LocalDateTime.of(2026, 11, 9, 14, 5, 0));
        return model;
    }

    @Test
    @DisplayName("repeated alerts are persisted with a running count, never 0")
    void countIsPersisted() {
        service.collect(suricataAlert("Minor"), null);
        service.collect(suricataAlert("Minor"), null);
        service.collect(suricataAlert("Minor"), null);

        ArgumentCaptor<AlertEntity> captor = ArgumentCaptor.forClass(AlertEntity.class);
        verify(repository, times(3)).save(captor.capture());

        List<AlertEntity> saved = captor.getAllValues();
        assertEquals(1, saved.get(0).getCount().intValue(), "first occurrence counts as 1");
        assertEquals(2, saved.get(1).getCount().intValue(), "second occurrence counts as 2");
        assertEquals(3, saved.get(2).getCount().intValue(), "third occurrence counts as 3");
    }

    @Test
    @DisplayName("the de-duplication list keeps one entry per distinct alert")
    void listIsNotDuplicated() {
        service.collect(suricataAlert("Minor"), null);
        service.collect(suricataAlert("Minor"), null);

        assertEquals(1, service.getAlerts().size(),
                "the same alert must not be tracked twice (it used to be added before and after the lookup)");
        assertEquals(2L, service.getAlerts().get(0).getCount().longValue());
    }

    @Test
    @DisplayName("an alert whose metadata carries no signature_severity does not break the lookup")
    void missingSignatureSeverityIsTolerated() {
        service.collect(suricataAlert(null), null);

        assertDoesNotThrow(() -> service.collect(suricataAlert("Minor"), null),
                "a tracked alert without signature_severity used to NPE and the new alert was dropped");
        verify(repository, times(2)).save(any(AlertEntity.class));
    }

    @Test
    @DisplayName("distinct alerts are tracked separately")
    void distinctAlertsAreSeparate() {
        service.collect(suricataAlert("Minor"), null);
        AlertEventModel other = suricataAlert("Minor");
        other.setSrcIp("10.0.0.6");
        service.collect(other, null);

        assertEquals(2, service.getAlerts().size());
        assertEquals(1L, service.getAlerts().get(0).getCount().longValue());
        assertEquals(1L, service.getAlerts().get(1).getCount().longValue());
    }
}
