package ro.simavi.sphinx.dtm;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import ro.simavi.sphinx.dtm.entities.AssetCatalogueEntity;
import ro.simavi.sphinx.dtm.jpa.repositories.AssetCatalogueRepository;
import ro.simavi.sphinx.dtm.model.AssetModel;
import ro.simavi.sphinx.dtm.services.MessagingSystemService;
import ro.simavi.sphinx.dtm.services.impl.AssetCatalogueServiceImpl;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.mockito.Mockito.doAnswer;

/**
 * "Promote to known" used to delete the device: save() took the update-only branch, wrote nothing
 * but name and description (so the row stayed at typeId=2), and refreshDiscovery() then deleted
 * every typeId=2 row with that MAC - including the one just written.
 */
class AssetCataloguePromoteTest {

    private static final String MAC = "10:15:17:c3:df:d8";

    private final Map<Long, AssetCatalogueEntity> rows = new LinkedHashMap<>();
    private final AtomicLong sequence = new AtomicLong(0);

    private AssetCatalogueRepository repository;
    private MessagingSystemService messagingSystemService;
    private AssetCatalogueServiceImpl service;

    @BeforeEach
    void setUp() {
        repository = mock(AssetCatalogueRepository.class);
        messagingSystemService = mock(MessagingSystemService.class);

        when(repository.findAll()).thenAnswer(invocation -> new ArrayList<>(rows.values()));
        when(repository.findById(any(Long.class))).thenAnswer(invocation ->
                Optional.ofNullable(rows.get(invocation.getArgument(0, Long.class))));
        when(repository.save(any(AssetCatalogueEntity.class))).thenAnswer(invocation -> {
            AssetCatalogueEntity entity = invocation.getArgument(0);
            if (entity.getId() == null) {
                entity.setId(sequence.incrementAndGet());
            }
            rows.put(entity.getId(), entity);
            return entity;
        });
        doAnswer(invocation -> {
            rows.remove(invocation.getArgument(0, Long.class));
            return null;
        }).when(repository).deleteById(any(Long.class));

        service = new AssetCatalogueServiceImpl(repository, messagingSystemService);
    }

    private AssetCatalogueEntity seed(Long typeId, String name) {
        AssetCatalogueEntity entity = new AssetCatalogueEntity();
        entity.setId(sequence.incrementAndGet());
        entity.setPhysicalAddress(MAC);
        entity.setIp("10.0.0.21");
        entity.setLastTouchDate(LocalDateTime.of(2026, 11, 9, 14, 5, 0));
        entity.setTypeId(typeId);
        entity.setName(name);
        rows.put(entity.getId(), entity);
        return entity;
    }

    private void dump(String when) {
        System.out.println("--- ASSETS " + when + " promote ---");
        System.out.printf("%-4s %-20s %-18s %-8s %s%n", "id", "physical_address", "asset_name", "type_id", "ip");
        for (AssetCatalogueEntity row : rows.values()) {
            System.out.printf("%-4s %-20s %-18s %-8s %s%n", row.getId(), row.getPhysicalAddress(),
                    row.getName() == null ? "-" : row.getName(), row.getTypeId(), row.getIp());
        }
        System.out.println("rows=" + rows.size());
    }

    @Test
    @DisplayName("promoting a discovered device keeps the row and flips it to typeId=1")
    void promoteKeepsTheDevice() {
        AssetCatalogueEntity discovered = seed(2L, null);
        dump("before");

        AssetModel promote = new AssetModel();
        promote.setId(String.valueOf(discovered.getId()));
        promote.setPhysicalAddress(MAC);
        promote.setName("3rd floor printer");
        promote.setDescription("promoted from discovery");
        promote.setTypeId(1);

        service.save(promote);
        dump("after");

        assertEquals(1, rows.size(), "the promoted device must still exist");
        AssetCatalogueEntity promoted = rows.values().iterator().next();
        assertEquals(discovered.getId(), promoted.getId(), "promotion keeps the same row");
        assertEquals(1L, promoted.getTypeId().longValue(), "typeId must become 1 (known asset)");
        assertEquals("3rd floor printer", promoted.getName());
        assertEquals("promoted from discovery", promoted.getDescription());
        assertEquals(MAC, promoted.getPhysicalAddress());
        assertEquals("10.0.0.21", promoted.getIp(), "ip collected by discovery is preserved");

        // the dtm-asset message must describe a row that still exists
        verify(messagingSystemService, times(1)).sendAsset(any());
    }

    @Test
    @DisplayName("refreshDiscovery still removes the leftover discovery duplicate")
    void duplicateDiscoveryRowIsStillCleanedUp() {
        AssetCatalogueEntity known = seed(1L, "server-a");
        seed(2L, null); // duplicate discovery row for the same MAC
        assertEquals(2, rows.size());

        AssetModel promote = new AssetModel();
        promote.setId(String.valueOf(known.getId()));
        promote.setPhysicalAddress(MAC);
        promote.setName("server-a");
        promote.setDescription("renamed");
        promote.setTypeId(1);

        service.save(promote);

        assertEquals(1, rows.size(), "the discovery duplicate is dropped");
        AssetCatalogueEntity remaining = rows.values().iterator().next();
        assertEquals(1L, remaining.getTypeId().longValue());
        assertEquals("renamed", remaining.getDescription());
    }

    @Test
    @DisplayName("an id from the request body cannot redirect the write to another device")
    void clientSuppliedIdCannotHitAnotherDevice() {
        AssetCatalogueEntity other = seed(1L, "unrelated");
        other.setPhysicalAddress("aa:bb:cc:dd:ee:ff");
        AssetCatalogueEntity discovered = seed(2L, null);

        AssetModel promote = new AssetModel();
        promote.setId(String.valueOf(other.getId())); // wrong id, right MAC
        promote.setPhysicalAddress(MAC);
        promote.setName("3rd floor printer");
        promote.setTypeId(1);

        service.save(promote);

        AssetCatalogueEntity untouched = rows.get(other.getId());
        assertNotNull(untouched);
        assertEquals("unrelated", untouched.getName(), "the other device must not be renamed");

        AssetCatalogueEntity promoted = rows.get(discovered.getId());
        assertNotNull(promoted, "the device named by the MAC is the one that gets promoted");
        assertEquals("3rd floor printer", promoted.getName());
        assertEquals(1L, promoted.getTypeId().longValue());
    }

    @Test
    @DisplayName("every MAC in the catalogue survives a promote (none is left orphaned)")
    void catalogueRowCountIsStable() {
        seed(2L, null);
        List<String> before = new ArrayList<>();
        rows.values().forEach(r -> before.add(r.getPhysicalAddress()));

        AssetModel promote = new AssetModel();
        promote.setPhysicalAddress(MAC);
        promote.setName("printer");
        promote.setTypeId(1);
        service.save(promote);

        for (String mac : before) {
            boolean stillThere = rows.values().stream().anyMatch(r -> mac.equals(r.getPhysicalAddress()));
            assertTrue(stillThere, "MAC " + mac + " disappeared from the catalogue");
        }
    }
}
