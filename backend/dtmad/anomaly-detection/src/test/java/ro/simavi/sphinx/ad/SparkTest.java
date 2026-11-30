package ro.simavi.sphinx.ad;

import org.apache.spark.SparkConf;
import org.apache.spark.api.java.JavaRDD;
import org.apache.spark.api.java.JavaSparkContext;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import java.util.Arrays;
import java.util.Collections;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;

/**
 * Every AD algorithm runs on the Spark context SparkConfig builds, so if Spark cannot start,
 * nothing in the module works. It has broken twice this way: Spring Boot 2.3 pinned netty at
 * 4.1.49 while Spark 3.5.7 calls a PooledByteBufAllocator constructor that only exists from
 * 4.1.96 (fixed in b8ffef8f), and on JDK 21 Spark dies with
 * "NoSuchMethodException java.nio.DirectByteBuffer.&lt;init&gt;(long,int)".
 *
 * <p>Neither failure is visible until a job is submitted, so this submits one. It builds its own
 * local context instead of autowiring the Spring one: the point is Spark, and a @SpringBootTest
 * would make this need Postgres and HBase.
 */
class SparkTest {

    // One context for the class: Spark allows only one per JVM, and a per-test context logs
    // "Another SparkContext is being constructed" and leaks the first.
    private static JavaSparkContext sparkContext;

    @BeforeAll
    static void startSpark() {
        SparkConf conf = new SparkConf()
                .setAppName("ad-spark-smoke")
                .setMaster("local[1]")
                // Spark otherwise binds to whatever the hostname resolves to, which fails on a
                // host with several interfaces (start-ad.sh exports SPARK_LOCAL_IP for the same
                // reason).
                .set("spark.driver.host", "127.0.0.1")
                .set("spark.driver.bindAddress", "127.0.0.1")
                .set("spark.ui.enabled", "false");
        sparkContext = new JavaSparkContext(conf);
    }

    @AfterAll
    static void stopSpark() {
        if (sparkContext != null) {
            sparkContext.close();
        }
    }

    @Test
    @DisplayName("Spark runs a job end to end on this JDK and netty version")
    void sparkRunsAJob() {
        JavaRDD<String> lines = sparkContext.parallelize(Collections.singletonList("1 2 3"));

        int sum = lines
                .flatMap(line -> Arrays.asList(line.split(" ")).iterator())
                .filter(token -> !token.isEmpty())
                .map(Integer::valueOf)
                .reduce(Integer::sum);

        assertEquals(6, sum);
    }

    @Test
    @DisplayName("a shuffle works - this is the stage that needs netty")
    void aShuffleWorks() {
        // reduceByKey forces a shuffle, which is what goes through Spark's netty-based block
        // transfer service; the map-only job above would pass even with a broken network layer.
        List<scala.Tuple2<String, Integer>> counted = sparkContext
                .parallelize(Arrays.asList("dns", "http", "dns"))
                .mapToPair(word -> new scala.Tuple2<>(word, 1))
                .reduceByKey(Integer::sum)
                .collect();

        assertEquals(2, counted.size());
        assertEquals(3, counted.stream().mapToInt(scala.Tuple2::_2).sum());
    }
}
