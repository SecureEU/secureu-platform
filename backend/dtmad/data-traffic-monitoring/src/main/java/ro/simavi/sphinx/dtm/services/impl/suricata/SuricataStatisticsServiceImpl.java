package ro.simavi.sphinx.dtm.services.impl.suricata;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import ro.simavi.sphinx.dtm.model.event.MetricModel;
import ro.simavi.sphinx.model.event.alert.SphinxModel;
import ro.simavi.sphinx.dtm.services.suricata.SuricataStatisticsService;

import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

@Service
public class SuricataStatisticsServiceImpl implements SuricataStatisticsService {

    private static final Logger logger = LoggerFactory.getLogger(SuricataStatisticsServiceImpl.class);

    private static final String PKTS = "pkts";
    private static final String BYTES = "bytes";
    private static final String MAX_PKT_SIZE = "max_pkt_size";
    private static final String AVG_PKT_SIZE = "avg_pkt_size";

    private static final String[] DECODER_FIELDS =
            new String[]{PKTS, BYTES, MAX_PKT_SIZE, AVG_PKT_SIZE, "ethernet", "tcp", "udp", "ipv4", "ipv6"};

    /**
     * Global view, kept as the aggregate of every reporting instance. It used to be REPLACED by
     * whichever instance reported last, so the summary cards never matched the sum of the
     * per-instance rows they sit above.
     */
    private volatile HashMap<String,String> decoderHashMap = new HashMap<>();

    private final Map<String, HashMap<String, String>> decoderPerInstanceHashMap = new ConcurrentHashMap<>();

    public void collect(MetricModel metricModel){
        if (!isDtmSuricata(metricModel)){
            return;
        }
        HashMap<String,String> instanceStatistics = getDecoderHashMap(metricModel);
        if (instanceStatistics==null){
            return;
        }
        String hostname = metricModel.getHost()==null?"unknown":metricModel.getHost();
        decoderPerInstanceHashMap.put(hostname, instanceStatistics);
        decoderHashMap = aggregate();
    }

    public HashMap<String,String> getDecoderStatistics(){
        return decoderHashMap;
    }

    public HashMap<String, HashMap<String, String>>  getDecoderPerInstanceStatistics(){
        return new HashMap<>(decoderPerInstanceHashMap);
    }

    private boolean isDtmSuricata(MetricModel metricModel){
        if (metricModel==null){
            return false;
        }
        SphinxModel sphinx = metricModel.getSphinxModel();
        if (sphinx==null){
            return false;
        }
        return "suricata".equals(sphinx.getTool()) && "dtm".equals(sphinx.getComponent());
    }

    private HashMap<String,String> getDecoderHashMap(MetricModel metricModel){

        if (metricModel.getStats()==null){
            return null;
        }
        Object decoder = metricModel.getStats().get("decoder");
        if (!(decoder instanceof Map)){
            logger.warn("suricata metric without a decoder block from host {}", metricModel.getHost());
            return null;
        }
        Map<?,?> map = (Map<?,?>) decoder;

        HashMap<String,String> decoderHashMap = new HashMap<>();
        for(String field:DECODER_FIELDS){
            // A missing counter used to NPE on .toString() and take the whole statistics request
            // down with a 500; report it as absent instead.
            Object value = map.get(field);
            decoderHashMap.put(field, value==null?"0":value.toString());
        }

        return decoderHashMap;
    }

    /**
     * Counters add up across instances; the packet sizes do not, so max_pkt_size takes the largest
     * value reported and avg_pkt_size is recomputed from the aggregated bytes and packets.
     */
    private HashMap<String,String> aggregate(){
        HashMap<String,Long> totals = new HashMap<>();
        long maxPktSize = 0L;

        for(HashMap<String,String> instanceStatistics: decoderPerInstanceHashMap.values()){
            for(String field:DECODER_FIELDS){
                if (AVG_PKT_SIZE.equals(field)){
                    continue;
                }
                Long value = toLong(instanceStatistics.get(field));
                if (value==null){
                    continue;
                }
                if (MAX_PKT_SIZE.equals(field)){
                    maxPktSize = Math.max(maxPktSize, value);
                }else{
                    totals.put(field, totals.getOrDefault(field, 0L) + value);
                }
            }
        }

        HashMap<String,String> aggregated = new HashMap<>();
        for(String field:DECODER_FIELDS){
            if (MAX_PKT_SIZE.equals(field) || AVG_PKT_SIZE.equals(field)){
                continue;
            }
            aggregated.put(field, String.valueOf(totals.getOrDefault(field, 0L)));
        }
        aggregated.put(MAX_PKT_SIZE, String.valueOf(maxPktSize));

        long packets = totals.getOrDefault(PKTS, 0L);
        long bytes = totals.getOrDefault(BYTES, 0L);
        aggregated.put(AVG_PKT_SIZE, String.valueOf(packets>0 ? bytes/packets : 0L));

        return aggregated;
    }

    private Long toLong(String value){
        if (value==null){
            return null;
        }
        try {
            return Long.valueOf(value.trim());
        }catch (NumberFormatException e){
            logger.debug("non numeric suricata decoder counter [{}]", value);
            return null;
        }
    }

}
