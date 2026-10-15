// Add these to your existing scopes package

package scopes

import "gorm.io/gorm"

// Agent Version Scopes

func ByVersion(version string) func(db *gorm.DB) *gorm.DB {
	return func(db *gorm.DB) *gorm.DB {
		return db.Where("version = ?", version)
	}
}

func ByIsActive(isActive int) func(db *gorm.DB) *gorm.DB {
	return func(db *gorm.DB) *gorm.DB {
		return db.Where("is_active = ?", isActive)
	}
}

func ByRolloutStage(stage string) func(db *gorm.DB) *gorm.DB {
	return func(db *gorm.DB) *gorm.DB {
		return db.Where("rollout_stage = ?", stage)
	}
}

// Executable scopes for single version approach
func ByAgentVersionID(versionID int64) func(db *gorm.DB) *gorm.DB {
	return func(db *gorm.DB) *gorm.DB {
		return db.Where("agent_version_id = ?", versionID)
	}
}

func ByNotAgentVersionID(versionID int64) func(db *gorm.DB) *gorm.DB {
	return func(db *gorm.DB) *gorm.DB {
		return db.Where("agent_version_id != ?", versionID)
	}
}

// Platform-specific scopes for executables
