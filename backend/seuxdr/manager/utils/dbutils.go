package utils

import (
	"SEUXDR/manager/api/encryptionservice"
	"SEUXDR/manager/db"
	"SEUXDR/manager/logging"
	"crypto/aes"
	"crypto/cipher"
	"crypto/rand"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"os"
	"path/filepath"
	"runtime"
	"sync"

	"github.com/google/uuid"
	"gorm.io/gorm"
)

// NOTE: run the manager suite with `go test -p 1 ./manager/...`.
// Five test packages os.Chdir into manager/ and then address certs/ and
// storage/ by relative path, so running packages in parallel makes them
// delete each other's fixtures ("open certs/test_ca_crt.pem: no such file
// or directory"). -p 1 serialises packages and the suite is green.

// Each InitTestDb call gets its own sqlite file. The DSN uses cache=shared,
// so a handle left open by a finished test keeps the old file alive in
// sqlite's shared cache; reusing one fixed name then made every later write
// in the same package fail with "attempt to write a readonly database".
var (
	testDBMu   sync.Mutex
	testDBPath string
	testDBPool *gorm.DB
)

// migrationsPath must be absolute: `go test` runs each package with its own
// directory as the working directory, so a relative path resolved against it
// finds no migrations and every table is silently missing.
var migrationsPath = filepath.Join(managerDir(), "database", "migrations")

// managerDir returns .../backend/seuxdr/manager, derived from this file's own
// location (manager/utils/dbutils.go) rather than the working directory.
func managerDir() string {
	_, thisFile, _, ok := runtime.Caller(0)
	if !ok {
		return "."
	}
	return filepath.Dir(filepath.Dir(thisFile))
}

func InitTestDb(fKeysEnabled bool) (db.DBClient, error) {
	var client db.DBClient
	err := os.MkdirAll("storage", os.ModePerm) // Use os.ModePerm for default permissions
	if err != nil {
		return client, err
	}

	path := filepath.Join("storage", "test-"+uuid.NewString()+".db")
	if client, err = db.NewDBClient(path, migrationsPath, fKeysEnabled); err != nil {
		return client, err
	}

	testDBMu.Lock()
	testDBPath, testDBPool = path, client.DB
	testDBMu.Unlock()

	return client, nil
}

func RemoveTestDb() {
	testDBMu.Lock()
	path, pool := testDBPath, testDBPool
	testDBPath, testDBPool = "", nil
	testDBMu.Unlock()

	// Close before unlinking, or the shared cache keeps serving the old file.
	if pool != nil {
		if sqlDB, err := pool.DB(); err == nil {
			sqlDB.Close()
		}
	}

	// Best effort: a test that failed before InitTestDb leaves no file behind,
	// and killing the test binary over that hides the real failure.
	if path == "" {
		return
	}
	if err := os.Remove(path); err != nil && !os.IsNotExist(err) {
		log.Printf("could not remove %s: %v", path, err)
	}
}

func CreateOrgGroupAgent(pool *gorm.DB) (db.Organisation, db.Group, db.Agent, error) {
	var newOrg db.Organisation
	var newGroup db.Group
	var newAgent db.Agent

	orgRepo := db.NewOrganisationsRepository(pool)
	groupRepo := db.NewGroupRepository(pool)
	agentRepo := db.NewAgentRepository(pool)
	newOrg = db.Organisation{Name: "Clone Systems", Code: "CS", ApiKey: uuid.NewString()}

	err := orgRepo.Create(&newOrg)
	if err != nil {
		return newOrg, newGroup, newAgent, err
	}
	newGroup = db.Group{Name: "Clone Systems Office", LicenseKey: uuid.NewString(), OrgID: newOrg.ID}
	err = groupRepo.Create(&newGroup)
	if err != nil {
		return newOrg, newGroup, newAgent, err
	}

	// Specify the length of the key: 16 bytes for AES-128, 24 bytes for AES-192, or 32 bytes for AES-256
	keyLength := 32 // AES-256

	// Create a byte slice to hold the key
	key := make([]byte, keyLength)

	// Fill the key slice with secure random bytes
	_, err = io.ReadFull(rand.Reader, key)
	if err != nil {

		return newOrg, newGroup, newAgent, err
	}

	// TODO: need to get version from table
	// version := "1.0"

	// Store unencrypted key here and mock response of encryption service later
	newAgent = db.Agent{Name: "agent-1.local", GroupID: &newGroup.ID, AgentID: uuid.New().String(), EncryptionKey: key}
	err = agentRepo.Create(&newAgent)
	if err != nil {
		return newOrg, newGroup, newAgent, err
	}
	return newOrg, newGroup, newAgent, err
}

func CreateOrgGroupAgentWithEncryption(pool *gorm.DB, prvKey, publicKey string, logger logging.EULogger) (db.Organisation, db.Group, db.Agent, []byte, error) {
	var newOrg db.Organisation
	var newGroup db.Group
	var newAgent db.Agent
	var key []byte

	orgRepo := db.NewOrganisationsRepository(pool)
	groupRepo := db.NewGroupRepository(pool)
	agentRepo := db.NewAgentRepository(pool)
	newOrg = db.Organisation{Name: "Clone Systems", Code: "CS", ApiKey: uuid.NewString()}

	err := orgRepo.Create(&newOrg)
	if err != nil {
		return newOrg, newGroup, newAgent, key, err
	}
	newGroup = db.Group{Name: "Clone Systems Office", LicenseKey: uuid.NewString(), OrgID: newOrg.ID}
	err = groupRepo.Create(&newGroup)
	if err != nil {
		return newOrg, newGroup, newAgent, key, err
	}

	// Specify the length of the key: 16 bytes for AES-128, 24 bytes for AES-192, or 32 bytes for AES-256
	keyLength := 32 // AES-256

	// Create a byte slice to hold the key
	key = make([]byte, keyLength)

	// Fill the key slice with secure random bytes
	_, err = io.ReadFull(rand.Reader, key)
	if err != nil {

		return newOrg, newGroup, newAgent, key, err
	}

	encrSvc, err := encryptionservice.NewEncryptionService(prvKey, publicKey, logger)
	if err != nil {
		return newOrg, newGroup, newAgent, key, err
	}
	// encrypt the key for storage
	encryptedKey, err := encrSvc.EncryptAESKeyWithKEK(key)
	if err != nil {
		return newOrg, newGroup, newAgent, key, err
	}

	// TODO: need to get version from table
	// version := "1.0"

	// Store unencrypted key here and mock response of encryption service later
	newAgent = db.Agent{Name: "agent-1.local", GroupID: &newGroup.ID, AgentID: uuid.New().String(), EncryptionKey: encryptedKey}
	err = agentRepo.Create(&newAgent)
	if err != nil {
		return newOrg, newGroup, newAgent, key, err
	}
	return newOrg, newGroup, newAgent, key, err
}

func MockEncryptedPayload(key []byte, payload any) ([]byte, error) {
	jsonData, err := json.Marshal(payload)
	if err != nil {
		return nil, err
	}

	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}

	gcm, err := cipher.NewGCM(block)
	if err != nil {
		return nil, err
	}

	nonce := make([]byte, gcm.NonceSize())
	if _, err := io.ReadFull(rand.Reader, nonce); err != nil {
		return nil, err
	}

	ciphertext := gcm.Seal(nonce, nonce, jsonData, nil)
	return ciphertext, nil
}

func DeleteAllFilesInDir(dirPath string) error {
	// Get all files in the directory
	files, err := os.ReadDir(dirPath)
	if err != nil {
		return fmt.Errorf("failed to read directory: %v", err)
	}

	// Loop over files and delete each one
	for _, file := range files {
		filePath := filepath.Join(dirPath, file.Name())

		// Check if it's a file and not a directory
		if !file.IsDir() {
			err = os.Remove(filePath)
			if err != nil {
				return fmt.Errorf("failed to delete file %s: %v", filePath, err)
			}
		}
	}
	return nil
}
