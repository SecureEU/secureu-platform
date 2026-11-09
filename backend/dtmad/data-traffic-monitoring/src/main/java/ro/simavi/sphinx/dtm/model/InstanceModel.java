package ro.simavi.sphinx.dtm.model;

import lombok.Getter;
import lombok.Setter;
import javax.validation.constraints.NotBlank;
import javax.validation.constraints.Size;

@Getter
@Setter
public class InstanceModel {

    private Long id;

    @NotBlank
    @Size(max = 255)
    private String name;

    @NotBlank
    @Size(max = 255)
    private String key;

    private String description;

    private Boolean enabled;

    @NotBlank
    @Size(max = 255)
    private String url;

    private Boolean up;

    private Boolean isMaster;

    private Boolean hasTshark;

    private Boolean hasSuricata;
}
