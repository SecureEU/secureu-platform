package ro.simavi.sphinx.dtm.handlers;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Profile;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.messaging.handler.annotation.Payload;
import org.springframework.stereotype.Component;
import ro.simavi.sphinx.dtm.model.event.MetricModel;
import ro.simavi.sphinx.dtm.services.AlertService;
import ro.simavi.sphinx.dtm.services.EventService;
import ro.simavi.sphinx.dtm.services.NetworkPersistService;
import ro.simavi.sphinx.dtm.services.StatisticsService;
import ro.simavi.sphinx.model.event.AlertEventModel;
import ro.simavi.sphinx.model.event.EventModel;
import ro.simavi.sphinx.model.event.alertStix.StixModelAlert;
import ro.simavi.sphinx.util.PackageFields;

import java.io.IOException;
import java.util.Collections;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

@Component
@Profile("!agent")
public class KafkaHandler {

    private static final Logger LOGGER = LoggerFactory.getLogger(KafkaHandler.class);

    /** dtm-package record lengths already reported, so the mismatch is logged once per length. */
    private final Set<Integer> reportedFieldCounts = Collections.newSetFromMap(new ConcurrentHashMap<>());

    private final AlertService alertService;

    private final StatisticsService statisticsService;

    private final EventService eventService;

    @Autowired
    private NetworkPersistService networkPersistService;

    public KafkaHandler(AlertService alertService,
                        StatisticsService statisticsService,
                        EventService eventService){
        this.alertService = alertService;
        this.statisticsService = statisticsService;
        this.eventService = eventService;
    }

/*
    @KafkaListener(topics = "${topic.metric}", groupId = "${kafka.group.id}")
    public void receiveMessage(@Payload MetricModel metricModel) {
        //LOGGER.info("Received Messasge in group DTM:" + message);
        tsharkStatisticsService.collect(metricModel);
    }
*/


    @KafkaListener(topics = "${topic.metric}", groupId = "${kafka.group.id}")
    public void receiveMetric(@Payload String metricModelString) {
        //LOGGER.info("Received Messasge in group DTM:" + message);
       // tsharkStatisticsService.collect(metricModel);

        ObjectMapper mapper = new ObjectMapper();

        try {
            MetricModel metricModel = mapper.readValue(metricModelString, MetricModel.class);
            statisticsService.collect(metricModel);
        } catch (IOException | RuntimeException e) {
            logPoison("metric", metricModelString, e);
        }
    }

    @KafkaListener(topics = "${topic.alert}", groupId = "${kafka.group.id}")
    public void receiveAlert(@Payload String alertModelString) {
        ObjectMapper mapper = new ObjectMapper();

        try {
            StixModelAlert stixAlertModel = mapper.readValue(alertModelString, StixModelAlert.class);
            AlertEventModel alertModel = mapper.readValue(alertModelString, AlertEventModel.class);
            alertService.collect(alertModel, stixAlertModel);
        } catch (IOException | RuntimeException e) {
            logPoison("alert", alertModelString, e);
        }
    }

    @KafkaListener(topics = "${topic.event}", groupId = "${kafka.group.id}")
    public void receiveEvent(@Payload String eventModelString) {
        //LOGGER.info("Received Messasge in group DTM:" + message);
        // tsharkStatisticsService.collect(metricModel);

        ObjectMapper mapper = new ObjectMapper();

        try {
            EventModel eventModel = mapper.readValue(eventModelString, EventModel.class);
            eventService.collect(eventModel);
        } catch (IOException | RuntimeException e) {
            logPoison("event", eventModelString, e);
        }
    }

    @KafkaListener(topics = "${topic.package}", groupId = "${kafka.group.id}")
    public void receiveMessage(@Payload String message) {
//        LOGGER.info("Received Messasge in group Anomaly Detection:" + message);
        if (message==null){
            return;
        }
        String[] pcapMessage = message.split("\t",-1);
        if (pcapMessage.length != PackageFields.FIELD_COUNT) {
            // A short record is a producer/consumer contract break, not a poison payload: the
            // detectors index up to PackageFields.PCAP_FILE and would throw deep inside the
            // listener. Report the mismatch itself, once per distinct length so a misconfigured
            // capture cannot fill the log at packet rate.
            if (reportedFieldCounts.add(pcapMessage.length)) {
                LOGGER.error("dtm-package producer/consumer mismatch: got {} tab separated fields, "
                                + "expected {} ({} tshark fields + {} trailer fields). Check the -e list "
                                + "and the appended username/hostname/filterCode/fromPcap/pcapFile trailer "
                                + "in the capture producer. First record: [{}]",
                        pcapMessage.length, PackageFields.FIELD_COUNT,
                        PackageFields.TSHARK_FIELDS.length, PackageFields.TRAILER_FIELDS.length,
                        preview(message));
            }
            return;
        }
        try {
            eventService.collect(pcapMessage);
        } catch (RuntimeException e) {
            logPoison("package", message, e);
        }
    }

    @KafkaListener(topics = "${topic.dss-dtm-record}", groupId = "${kafka.group.id}")
    public Boolean receiveNotifications() {
        try {
            return networkPersistService.persist();
        } catch (RuntimeException e) {
            LOGGER.error("dss-dtm-record notification failed: {}", e.toString());
            return Boolean.FALSE;
        }
    }

    /**
     * A record that cannot be processed is dropped here instead of propagating: letting it
     * out makes spring-kafka re-deliver the same record ten times and stall the partition
     * behind it. The payload is truncated so one oversized message cannot flood the log.
     */
    private void logPoison(String topic, String message, Exception e) {
        LOGGER.error("discarding unprocessable {} record [{}]: {}", topic, preview(message), e.toString());
    }

    private static String preview(String message) {
        return message==null ? "null"
                : (message.length() > 512 ? message.substring(0, 512) + "..." : message);
    }

}
