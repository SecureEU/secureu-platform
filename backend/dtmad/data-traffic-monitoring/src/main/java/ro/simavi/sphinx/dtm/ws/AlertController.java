package ro.simavi.sphinx.dtm.ws;

import io.swagger.annotations.ApiOperation;
import org.springframework.data.domain.Page;
import org.springframework.format.annotation.DateTimeFormat;
import org.springframework.web.bind.annotation.*;
import ro.simavi.sphinx.dtm.entities.AlertEntity;
import ro.simavi.sphinx.dtm.services.AlertService;
import ro.simavi.sphinx.model.event.AlertEventModel;

import java.util.Date;
import java.util.List;

@RestController
@RequestMapping("/alert")
public class AlertController {

    /** Upper bound for any single page of alerts, so a caller cannot ask for the whole table. */
    private static final int MAX_PAGE_SIZE = 1000;

    private final AlertService alertService;

    public AlertController(AlertService alertService){
        this.alertService = alertService;
    }

    @GetMapping(value = {"/all","/getAlerts"})
    @ApiOperation(value = "Return the last alert list (collected from Kafka)")
    public List<AlertEntity> getAlerts(@RequestParam(required=false) @DateTimeFormat(pattern = "yyyy-MM-dd") Date date ,
                                       @RequestParam(defaultValue = "10") Long limit) {
        return alertService.getAlerts(date, clamp(limit));
    }


    @GetMapping(value = "/all/{prefix}")
    public Page<AlertEntity> getAlertFiler(@PathVariable(name = "prefix") String prefix,
                                              @RequestParam(defaultValue = "0") Integer pageNo,
                                              @RequestParam(defaultValue = "5") Integer pageSize){
        Page<AlertEntity> page = alertService.getAlertFiler(prefix,
                Math.max(0, pageNo),
                (int) clamp(pageSize.longValue()));
        return page;
    }

    /** PageRequest rejects a size below 1 and happily tries to materialise a huge one. */
    private static long clamp(Long limit){
        if (limit==null || limit < 1){
            return 1L;
        }
        return Math.min(limit, MAX_PAGE_SIZE);
    }

    @GetMapping(value = "/clearAll")
    @ApiOperation(value = "Clear all last alerts")
    public List<AlertEventModel> clearAll() {
        this.alertService.removeAll();
        return alertService.getAlerts();
    }
}
