package ro.simavi.sphinx.dtm.ws;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;
import org.springframework.core.io.InputStreamResource;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestMethod;
import org.springframework.web.bind.annotation.RestController;

import javax.servlet.http.HttpServletResponse;
import java.io.BufferedInputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;

@RestController
@RequestMapping("/helper/log")
public class LogController {

    @Autowired
    private Environment environment;

    private static final Logger logger = LoggerFactory.getLogger(LogController.class);

    @RequestMapping(value = "show", method = RequestMethod.GET)
    public void getFile(HttpServletResponse response) throws IOException {

        File logFile = resolveLogFile();
        logger.info("display log file from: " + logFile.getAbsolutePath());

        try (InputStream is = new BufferedInputStream(new FileInputStream(logFile))) {
            response.setContentType(MediaType.TEXT_PLAIN_VALUE);
            org.apache.commons.io.IOUtils.copy(is, response.getOutputStream());
            response.flushBuffer();
        }
    }

    @RequestMapping("/download")
    public ResponseEntity<InputStreamResource> downloadFile1() throws IOException {

        File logFile = resolveLogFile();
        InputStreamResource resource = new InputStreamResource(new FileInputStream(logFile));

        return ResponseEntity.ok()
                // Content-Disposition
                .header(HttpHeaders.CONTENT_DISPOSITION, "attachment;filename=" + "dtm.txt")
                // Content-Type
                .contentType(MediaType.TEXT_PLAIN)
                .body(resource);
    }

    /**
     * logging.file.name is optional and the file only exists once the first rollover happened,
     * so both cases have to answer 404 instead of blowing up inside the handler.
     */
    private File resolveLogFile() {
        String loggingFileName = environment.getProperty("logging.file.name");
        if (loggingFileName==null || loggingFileName.trim().isEmpty()) {
            throw new ResourceNotFoundException("no log file is configured (logging.file.name)");
        }
        File logFile = new File(loggingFileName);
        if (!logFile.isFile() || !logFile.canRead()) {
            throw new ResourceNotFoundException("log file is not readable");
        }
        return logFile;
    }

}
