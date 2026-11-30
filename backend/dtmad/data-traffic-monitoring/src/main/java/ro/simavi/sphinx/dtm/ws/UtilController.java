package ro.simavi.sphinx.dtm.ws;

import org.apache.kafka.clients.admin.AdminClient;
import org.apache.kafka.clients.admin.ListTopicsOptions;
import org.apache.kafka.clients.admin.TopicListing;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.ConsumerRecords;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.common.PartitionInfo;
import org.apache.kafka.common.TopicPartition;
import org.apache.kafka.common.header.Header;
import org.apache.kafka.common.header.Headers;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Pageable;
import org.springframework.data.domain.Sort;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import ro.simavi.sphinx.dtm.entities.DtmCmdEntity;
import ro.simavi.sphinx.dtm.jpa.repositories.DtmCmdRepository;
import ro.simavi.sphinx.dtm.model.MessageModel;
import ro.simavi.sphinx.dtm.model.ResponseModel;
import ro.simavi.sphinx.dtm.services.MessagingSystemService;
import ro.simavi.sphinx.dtm.util.NetworkHelper;
import ro.simavi.sphinx.model.event.DtmCmdEventModel;

import java.io.IOException;
import java.time.Duration;
import java.time.LocalDateTime;
import java.util.*;
import java.util.concurrent.ExecutionException;
import java.util.stream.Collectors;

@RestController
@RequestMapping("/helper/util")
public class UtilController {

    private static final int POLL_TIMEOUT_MS = 200;

    /** Hard stop for the read loop below, so one request cannot hold the consumer forever. */
    private static final long READ_DEADLINE_MS = 5000;

    /** Topics this helper is allowed to read, matching the dtm-/ad- naming convention. */
    private static final java.util.regex.Pattern TOPIC_NAME =
            java.util.regex.Pattern.compile("^(dtm|ad)-[A-Za-z0-9._-]{1,200}$");

    @Autowired
    private Environment environment;

    private static final Logger logger = LoggerFactory.getLogger(UtilController.class);

    @Autowired
    private AdminClient adminClient;

    @Autowired
    private DtmCmdRepository dtmCmdRepository;

    @Autowired
    private MessagingSystemService messagingSystemService;

    @Autowired
    private KafkaConsumer<String,String> kafkaConsumer;

    @GetMapping(value = "/getActiveProfiles")
    public String[] getActiveProfiles() throws IOException {
        return environment.getActiveProfiles();
    }

    @GetMapping(value = "/getTopics")
    public List<String> getTopics() throws IOException, ExecutionException, InterruptedException {

        ListTopicsOptions listTopicsOptions = new ListTopicsOptions();
        listTopicsOptions.listInternal(true);

        List<String> topicList = new ArrayList<>();
        for (TopicListing topicListing : adminClient.listTopics().listings().get()) {
            String topicName = topicListing.name();
            if (topicName.startsWith("dtm-") || topicName.startsWith("ad-")) {
                topicList.add(topicName);
            }
        }

        return topicList;
    }

    @GetMapping(value = "/getLastCmd")
    public Iterable<DtmCmdEntity> getLastDtmCmd() throws IOException {
        Pageable pageable = PageRequest.of(0, 10, Sort.Direction.DESC, "id");
        return dtmCmdRepository.findWithPageable(pageable);
    }

    @GetMapping(value = "/sendKafkaCmdTest")
    public ResponseModel sendKafkaCmdTest() throws IOException {
        try {
            DtmCmdEventModel dtmCmdEventModel = getDtmCmdEventModel();
            messagingSystemService.sendDtmCmd(dtmCmdEventModel);
            return new ResponseModel("test: " + dtmCmdEventModel.getUuid(), Boolean.TRUE);
        } catch (Exception e) {
            logger.error("sendKafkaCmdTest failed", e);
            return new ResponseModel("could not publish the test command", Boolean.FALSE);
        }
    }

    private DtmCmdEventModel getDtmCmdEventModel() {
        UUID uuid = UUID.randomUUID();
        DtmCmdEventModel dtmCmdEventModel = new DtmCmdEventModel();
        dtmCmdEventModel.setHostname(NetworkHelper.getHostName());
        dtmCmdEventModel.setUsername(NetworkHelper.getUsername());
        dtmCmdEventModel.setInstanceKey(NetworkHelper.getInstanceKey());
        dtmCmdEventModel.setUuid(uuid.toString());
        dtmCmdEventModel.setMethod("-");
        dtmCmdEventModel.setUrl("/sendKafkaCmdTest");
        dtmCmdEventModel.setCreatedDate(LocalDateTime.now());
        return dtmCmdEventModel;
    }

    @GetMapping(value = "/getLastMessagesForTopic/{kafkaTopicName}")
    public List<MessageModel> getTopic(@PathVariable(name = "kafkaTopicName")String kafkaTopicName){

        if (kafkaTopicName==null || !TOPIC_NAME.matcher(kafkaTopicName).matches()){
            return Collections.emptyList();
        }

        // partitionsFor() on an unknown topic makes the broker create it when
        // auto.create.topics.enable is on, so the topic has to be looked up first.
        if (!topicExists(kafkaTopicName)){
            throw ResourceNotFoundException.of("topic", kafkaTopicName);
        }

        final int count = 100;

        // KafkaConsumer is explicitly not safe for multi-threaded access: two concurrent
        // requests through this handler used to fail with ConcurrentModificationException.
        synchronized (kafkaConsumer) {
            final List<PartitionInfo> partitionInfoSet = kafkaConsumer.partitionsFor(kafkaTopicName);
            if (partitionInfoSet==null || partitionInfoSet.isEmpty()){
                return Collections.emptyList();
            }

            final Collection<TopicPartition> partitions = partitionInfoSet
                    .stream()
                    .map(partitionInfo -> new TopicPartition(partitionInfo.topic(), partitionInfo.partition()))
                    .collect(Collectors.toList());
            kafkaConsumer.assign(partitions);

            try {
                final Map<TopicPartition, Long> latestOffsets = kafkaConsumer.endOffsets(partitions);

                for (TopicPartition partition : partitions) {
                    // seek back "count" records from the END offset: seeking from end-1 skipped
                    // the newest record
                    kafkaConsumer.seek(partition, Math.max(0, latestOffsets.get(partition) - count));
                }

                final Map<TopicPartition, List<ConsumerRecord<String,String>>> rawRecords = partitions
                        .stream()
                        .collect(Collectors.toMap(p -> p , p -> new ArrayList<>(count)));

                final long deadline = System.currentTimeMillis() + READ_DEADLINE_MS;
                boolean moreRecords = true;
                while (moreRecords && System.currentTimeMillis() < deadline) {
                    final ConsumerRecords<String, String> polled = kafkaConsumer.poll(Duration.ofMillis(POLL_TIMEOUT_MS));

                    moreRecords = false;
                    for (TopicPartition partition : polled.partitions()) {
                        List<ConsumerRecord<String, String>> records = polled.records(partition);
                        if (!records.isEmpty()) {
                            rawRecords.get(partition).addAll(records);
                            moreRecords = records.get(records.size() - 1).offset() < latestOffsets.get(partition) - 1;
                        }
                    }
                }

                List<ConsumerRecord<String,String>> list = rawRecords
                        .values()
                        .stream()
                        .flatMap(bucket -> bucket.subList(Math.max(0, bucket.size() - count), bucket.size()).stream())
                        .collect(Collectors.toList());

                return getMessages(list);
            } finally {
                // leave the shared consumer unsubscribed for the next caller
                kafkaConsumer.assign(Collections.emptyList());
            }
        }
    }

    private boolean topicExists(String topicName){
        try {
            return adminClient.listTopics().names().get().contains(topicName);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("interrupted while listing topics", e);
        } catch (ExecutionException e) {
            throw new IllegalStateException("could not list topics", e);
        }
    }

    public List<MessageModel> getMessages(List<ConsumerRecord<String,String>> records) {

        if (records != null) {
            final List<MessageModel> messageModelList = new ArrayList<MessageModel>();
            for (ConsumerRecord<String,String> record : records) {
                final MessageModel messageModel = new MessageModel();
                messageModel.setPartition(record.partition());
                messageModel.setOffset(record.offset());
                messageModel.setKey(record.key());
                messageModel.setMessage(record.value());
                messageModel.setHeaders(headersToMap(record.headers()));
                messageModel.setTimestamp(new Date(record.timestamp()));
                messageModelList.add(messageModel);
            }
            return messageModelList;
        } else {
            return Collections.emptyList();
        }
    }

    private static Map<String, String> headersToMap(Headers headers) {
        final TreeMap map = new TreeMap<String, String>();
        for (Header header : headers) {
            final byte[] value = header.value();
            map.put(header.key(), (value == null) ? null : new String(value));
        }
        return map;
    }

}
