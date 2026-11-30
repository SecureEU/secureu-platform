package ro.simavi.sphinx.ad.kernel.util;

import java.io.Serializable;
import java.text.DateFormat;
import java.text.SimpleDateFormat;
import java.util.Calendar;
import java.util.Date;

import ro.simavi.sphinx.util.FormatHelper;

public class AdmlDateUtil implements Serializable {

    public static String getTimestamp(){
        Date date = Calendar.getInstance().getTime();
        // 24-hour: a lowercase "hh" here stamped every afternoon alert twelve hours early.
        DateFormat dateFormat = new SimpleDateFormat(FormatHelper.STIX_TIMESTAMP);
        String strDate = dateFormat.format(date);

        return strDate;

    }

}
