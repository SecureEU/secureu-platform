package ro.simavi.sphinx.dtm;

import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import ro.simavi.sphinx.dtm.handlers.KafkaHandler;
import ro.simavi.sphinx.dtm.services.AlertService;
import ro.simavi.sphinx.dtm.services.EventService;
import ro.simavi.sphinx.dtm.services.StatisticsService;
import ro.simavi.sphinx.util.PackageFields;

import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Properties;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;

/**
 * Every producer of dtm-package and every consumer of it must agree on the number of columns:
 * capture.sh emitted 31 while the consumers read index 32 (PackageFields.HOSTNAME), so the
 * BlackWeb dark-web alert could never be raised - the ArrayIndexOutOfBounds fired exactly when a
 * blacklisted DNS query was seen and was swallowed as a poison record.
 */
class PackageFieldsContractTest {

    @Test
    @DisplayName("the index constants and the field name lists describe the same layout")
    void layoutIsSelfConsistent() {
        assertEquals(PackageFields.PCAP_FILE + 1, PackageFields.FIELD_COUNT);
        assertEquals(PackageFields.FIELD_COUNT, PackageFields.fields.length);
        assertEquals(PackageFields.WS_COL_INFO + 1, PackageFields.TSHARK_FIELDS.length);
        assertEquals(5, PackageFields.TRAILER_FIELDS.length);
        assertTrue(PackageFields.HOSTNAME < PackageFields.FIELD_COUNT,
                "consumers read HOSTNAME, so it has to be inside a well formed record");
        assertEquals("hostname", PackageFields.fields[PackageFields.HOSTNAME]);
        assertEquals("username", PackageFields.fields[PackageFields.USERNAME]);
        assertEquals("filterCode", PackageFields.fields[PackageFields.FILTER_CODE]);
        assertEquals("eth.src", PackageFields.fields[PackageFields.ETH_SRC]);
        assertEquals("dns.qry.name", PackageFields.fields[PackageFields.DNS_QRY_NAME]);
    }

    @Test
    @DisplayName("dtm.tool.tshark.fields emits exactly the tshark columns of the layout")
    void applicationPropertiesMatchesTheLayout() throws IOException {
        Properties properties = new Properties();
        try (InputStream in = getClass().getResourceAsStream("/application.properties")) {
            assertNotNull(in, "application.properties must be on the test classpath");
            properties.load(in);
        }
        String fields = properties.getProperty("dtm.tool.tshark.fields");
        assertNotNull(fields);

        int emitted = 0;
        for (String token : fields.trim().split("\\s+")) {
            if ("-e".equals(token)) {
                emitted++;
            }
        }
        assertEquals(PackageFields.TSHARK_FIELDS.length, emitted,
                "the -e list and PackageFields.TSHARK_FIELDS have to stay in step");
    }

    @Test
    @DisplayName("monitoring/tshark/capture.sh produces PackageFields.FIELD_COUNT columns")
    void captureScriptMatchesTheLayout() throws IOException {
        // surefire runs with the module directory as the working directory
        File captureScript = new File("../monitoring/tshark/capture.sh");
        Assumptions.assumeTrue(captureScript.isFile(),
                "capture.sh not reachable from " + new File(".").getAbsolutePath());

        String script = new String(Files.readAllBytes(captureScript.toPath()), StandardCharsets.UTF_8);

        int start = script.indexOf("TSHARK_FIELDS=(");
        assertTrue(start >= 0, "capture.sh must declare TSHARK_FIELDS");
        int end = script.indexOf(")", start);
        assertTrue(end > start);
        String body = script.substring(start + "TSHARK_FIELDS=(".length(), end);

        int scriptFields = 0;
        for (String line : body.split("\n")) {
            if (!line.trim().isEmpty()) {
                scriptFields++;
            }
        }
        assertEquals(PackageFields.TSHARK_FIELDS.length, scriptFields,
                "capture.sh -e list drifted from PackageFields.TSHARK_FIELDS");

        assertTrue(script.contains("EXPECTED_FIELD_COUNT=" + PackageFields.FIELD_COUNT),
                "capture.sh must assert the same total as PackageFields.FIELD_COUNT ("
                        + PackageFields.FIELD_COUNT + ")");
        // the five trailer columns the consumers index past _ws.col.Info
        assertTrue(script.contains("NO_FILTER_CODE"), "capture.sh must append the filterCode column");
    }

    @Test
    @DisplayName("a record with the wrong column count is rejected instead of reaching the detectors")
    void shortRecordsNeverReachTheDetectors() {
        EventService eventService = mock(EventService.class);
        KafkaHandler handler = new KafkaHandler(mock(AlertService.class), mock(StatisticsService.class), eventService);

        handler.receiveMessage(record(PackageFields.TSHARK_FIELDS.length)); // the old capture.sh output
        verify(eventService, never()).collect(any(String[].class));

        handler.receiveMessage(record(PackageFields.FIELD_COUNT));
        verify(eventService, times(1)).collect(any(String[].class));
    }

    private String record(int columns) {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < columns; i++) {
            if (i > 0) {
                sb.append('\t');
            }
            sb.append("c").append(i);
        }
        return sb.toString();
    }
}
