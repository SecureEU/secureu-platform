package ro.simavi.sphinx.ad;

import com.typesafe.config.Config;
import org.apache.spark.SparkContext;
import org.junit.jupiter.api.Disabled;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.core.env.Environment;
import ro.simavi.sphinx.ad.configuration.AdConfigProps;
import ro.simavi.sphinx.ad.kernel.enums.AdTools;
import ro.simavi.sphinx.ad.scala.kernel.SFlowMain;
import ro.simavi.sphinx.ad.services.AdConfigService;
import ro.simavi.sphinx.ad.services.MessagingSystemService;

import java.util.Map;

/**
 * The only test that exercises the Scala sFlow kernel: it runs {@link SFlowMain#run} over the
 * flows in HBase and publishes what it finds.
 *
 * <p>It is disabled rather than deleted. It needs a Spark cluster, an HBase/Zookeeper cluster
 * holding adml_sflows, a reachable Kafka and the sphinx Postgres schema, which is more than a
 * `mvn test` can stand up - and it asserts nothing today, so even with that infrastructure it
 * would only prove the run did not throw. Re-enable it alongside assertions on the returned
 * count when there is a fixture cluster to point it at; until then it reports as skipped instead
 * of erroring in Liquibase and hiding the tests that do run.
 */
@Disabled("needs Spark + HBase/Zookeeper + Kafka + Postgres; see the class comment")
@SpringBootTest
public class SFlowScalaTest {

    @Autowired
    private AdConfigProps adConfigProps;

    @Autowired
    private SparkContext sparkContext;

    @Autowired
    private AdConfigService adConfigService;

    @Autowired
    private MessagingSystemService messagingSystemService;

    @Test
    public void test(){

        Environment environment = SpringContext.getBean(Environment.class);
        String hbaseZookeeperQuorum = environment.getProperty("hbase.zookeeper.quorum");
        String clientPortString = environment.getProperty("hbase.zookeeper.property.clientPort");
        Integer hbaseZookeeperClientPort = 2181;
        try{
            hbaseZookeeperClientPort = Integer.parseInt(clientPortString);
        }catch (Exception e){

        }

        Map<String, Object> map = adConfigProps.getMap(AdTools.SFLOW);
        Config config = adConfigService.getMergeConfig(map);

        SFlowMain sFlowMain = new SFlowMain();
        int count = sFlowMain.run(config, sparkContext, messagingSystemService, hbaseZookeeperQuorum, hbaseZookeeperClientPort );
        System.out.println(count);
    }
}
