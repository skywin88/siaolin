export interface User {
	_id: string
	name: string
	email: string
	isAdmin: boolean
	avatar_url?: string
	previous_avatar_url?: string
	account_code?: string
	tier?: string
	role?: string
	tokens?: number
}

export interface TokenUser extends User {
	token: string
}

export interface PasswordUser extends User {
	password: string
}
