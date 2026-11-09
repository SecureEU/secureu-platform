package ro.simavi.sphinx.dtm.model;

import lombok.Getter;
import lombok.Setter;
import javax.validation.constraints.NotBlank;
import javax.validation.constraints.Size;

@Getter
@Setter
public class ProcessFilterModel {

    private Long id;

    @NotBlank
    @Size(max = 255)
    private String name;

    @Size(max = 4000)
    private String command;

    private String description;

    private String code;

    private Boolean canDelete;
}
