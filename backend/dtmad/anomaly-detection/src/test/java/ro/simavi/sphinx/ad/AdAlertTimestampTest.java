package ro.simavi.sphinx.ad;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.kafka.core.KafkaTemplate;
import ro.simavi.sphinx.ad.kernel.model.AdmlAlert;
import ro.simavi.sphinx.ad.model.StixAnomalyDetectionAlert;
import ro.simavi.sphinx.ad.services.impl.KafkaMessagingSystemServiceImpl;
import ro.simavi.sphinx.util.FormatHelper;

import java.text.SimpleDateFormat;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.Date;
import java.util.Locale;
import java.util.TimeZone;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;

/**
 * AD published the STIX created/modified timestamps with a lowercase "hh" (12-hour, no AM/PM
 * marker) while AdAlertServiceImpl parsed them with "HH". 14:05 was stored as 02:05 - wrong time,
 * wrong sort order and wrong day bucket, with nothing thrown anywhere.
 */
class AdAlertTimestampTest {

    /** The pattern AdAlertServiceImpl.toAlert() parses with. */
    private static final DateTimeFormatter CONSUMER =
            DateTimeFormatter.ofPattern(FormatHelper.STIX_TIMESTAMP).withLocale(Locale.ENGLISH);

    @Test
    @DisplayName("the shared STIX pattern is 24-hour")
    void patternIs24Hour() {
        assertTrue(FormatHelper.STIX_TIMESTAMP.contains("HH"),
                "producer and consumer share this pattern; it has to be 24-hour");
        assertFalse(FormatHelper.STIX_TIMESTAMP.contains("hh"),
                "a 12-hour pattern with no AM/PM marker loses the afternoon");
    }

    @Test
    @DisplayName("an afternoon timestamp survives the producer -> consumer round trip")
    void afternoonSurvivesTheRoundTrip() {
        Date afternoon = Date.from(LocalDateTime.of(2026, 11, 9, 14, 5, 0).toInstant(ZoneOffset.UTC));

        SimpleDateFormat producer = new SimpleDateFormat(FormatHelper.STIX_TIMESTAMP);
        producer.setTimeZone(TimeZone.getTimeZone("UTC"));
        String wire = producer.format(afternoon);

        assertEquals("2026-11-09 14:05:00", wire);
        assertEquals(LocalDateTime.of(2026, 11, 9, 14, 5, 0), LocalDateTime.parse(wire, CONSUMER));
    }

    @Test
    @DisplayName("the 12-hour pattern parses silently - which is why this was never noticed")
    void twelveHourPatternIsAcceptedByTheConsumer() {
        Date afternoon = Date.from(LocalDateTime.of(2026, 11, 9, 14, 5, 0).toInstant(ZoneOffset.UTC));

        SimpleDateFormat broken = new SimpleDateFormat("yyyy-MM-dd hh:mm:ss");
        broken.setTimeZone(TimeZone.getTimeZone("UTC"));
        String wire = broken.format(afternoon);

        assertEquals("2026-11-09 02:05:00", wire, "hh renders 14:05 as 02:05");
        // no exception: the consumer accepts it and stores a time twelve hours off
        assertEquals(2, LocalDateTime.parse(wire, CONSUMER).getHour());
    }

    @Test
    @DisplayName("KafkaMessagingSystemServiceImpl stamps a timestamp the consumer reads back")
    @SuppressWarnings("unchecked")
    void producerOutputParsesBackToTheSameInstant() {
        KafkaTemplate<String, StixAnomalyDetectionAlert> template = mock(KafkaTemplate.class);
        KafkaMessagingSystemServiceImpl service = new KafkaMessagingSystemServiceImpl(template);

        LocalDateTime before = LocalDateTime.now(ZoneOffset.UTC).withNano(0).minusSeconds(1);
        service.sendAlert(new AdmlAlert());
        LocalDateTime after = LocalDateTime.now(ZoneOffset.UTC).withNano(0).plusSeconds(1);

        ArgumentCaptor<StixAnomalyDetectionAlert> captor = ArgumentCaptor.forClass(StixAnomalyDetectionAlert.class);
        verify(template).send(any(), captor.capture());

        StixAnomalyDetectionAlert published = captor.getValue();
        assertNotNull(published.getObjects());
        assertEquals(3, published.getObjects().size());

        String created = published.getObjects().get(0).getCreated();
        LocalDateTime parsed = LocalDateTime.parse(created, CONSUMER);

        // The producer stamps UTC; parsing it back must land on the instant it was produced, not
        // twelve hours earlier.
        assertFalse(parsed.isBefore(before), "parsed " + parsed + " is before " + before + " (wire=" + created + ")");
        assertFalse(parsed.isAfter(after), "parsed " + parsed + " is after " + after + " (wire=" + created + ")");
    }
}
